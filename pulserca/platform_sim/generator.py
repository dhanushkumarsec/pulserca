"""Seeded platform simulator creating SQLite DB, JSONL logs, and ground truth."""

from __future__ import annotations

import json
import math
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from pulserca.config import DATA_DIR, DEFAULT_DB_PATH, LOGS_DIR, SCENARIOS_DIR
from pulserca.platform_sim.scenarios import (
    BASE_END_TIME,
    LINEAGE_EDGES,
    SCENARIOS,
    TOTAL_MINUTES,
    ScenarioSpec,
)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _diurnal_factor(dt: datetime) -> float:
    """Smooth 24h traffic multiplier peaking around 15:00 UTC and troughing around 04:00 UTC."""
    hour = dt.hour + dt.minute / 60.0
    # Peak ~1.35 at 15:00, trough ~0.65 at 03:00
    wave = math.sin(2.0 * math.pi * (hour - 9.0) / 24.0)
    return 1.0 + 0.35 * wave


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TABLE IF EXISTS metrics_timeseries;
        DROP TABLE IF EXISTS job_runs;
        DROP TABLE IF EXISTS change_events;
        DROP TABLE IF EXISTS schema_history;
        DROP TABLE IF EXISTS lineage_edges;

        CREATE TABLE metrics_timeseries (
            ts TEXT NOT NULL,
            component TEXT NOT NULL,
            metric TEXT NOT NULL,
            value REAL NOT NULL
        );

        CREATE TABLE job_runs (
            run_id TEXT PRIMARY KEY,
            job TEXT NOT NULL,
            start TEXT NOT NULL,
            end TEXT NOT NULL,
            status TEXT NOT NULL,
            rows_in INTEGER NOT NULL,
            rows_out INTEGER NOT NULL
        );

        CREATE TABLE change_events (
            ts TEXT NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('deploy', 'config', 'schema_change', 'infra')),
            component TEXT NOT NULL,
            author TEXT NOT NULL,
            description TEXT NOT NULL,
            version TEXT NOT NULL
        );

        CREATE TABLE schema_history (
            ts TEXT NOT NULL,
            "table" TEXT NOT NULL,
            "column" TEXT NOT NULL,
            change TEXT NOT NULL,
            old_type TEXT NOT NULL,
            new_type TEXT NOT NULL
        );

        CREATE TABLE lineage_edges (
            upstream TEXT NOT NULL,
            downstream TEXT NOT NULL
        );

        CREATE INDEX idx_metrics_comp_metric_ts ON metrics_timeseries(component, metric, ts);
        CREATE INDEX idx_metrics_ts ON metrics_timeseries(ts);
        CREATE INDEX idx_job_runs_job_start ON job_runs(job, start);
        CREATE INDEX idx_changes_ts ON change_events(ts);
        CREATE INDEX idx_schema_table_ts ON schema_history("table", ts);
        """
    )


def _baseline_series_specs() -> list[tuple[str, str]]:
    return [
        ("source_api", "row_count"),
        ("orders_raw", "row_count"),
        ("orders_raw", "kafka_consumer_lag"),
        ("orders_raw", "kafka_partition_lag"),
        ("orders_raw", "freshness_lag_sec"),
        ("orders_raw_p0", "kafka_partition_lag"),
        ("orders_raw_p1", "kafka_partition_lag"),
        ("orders_raw_p2", "kafka_partition_lag"),
        ("orders_raw_p3", "kafka_partition_lag"),
        ("ingest_orders", "job_duration_sec"),
        ("ingest_orders", "job_failure"),
        ("stg_orders", "row_count"),
        ("stg_orders", "null_rate_customer_id"),
        ("stg_orders", "null_rate_order_id"),
        ("stg_orders", "null_rate_amount"),
        ("stg_orders", "freshness_lag_sec"),
        ("transform_orders", "job_duration_sec"),
        ("transform_orders", "job_failure"),
        ("fct_orders", "row_count"),
        ("fct_orders", "duplicate_rate"),
        ("fct_orders", "freshness_lag_sec"),
        ("build_revenue_mart", "job_duration_sec"),
        ("build_revenue_mart", "job_failure"),
        ("mart_revenue_daily", "row_count"),
        ("mart_revenue_daily", "revenue_usd"),
        ("mart_revenue_daily", "freshness_lag_sec"),
        ("warehouse", "warehouse_cpu_pct"),
        ("warehouse", "query_queue_depth"),
        ("sync_inventory", "job_duration_sec"),
        ("sync_inventory", "job_failure"),
        ("dim_inventory", "row_count"),
        ("dim_inventory", "duplicate_rate"),
        ("dim_inventory", "freshness_lag_sec"),
        ("refresh_marketing_dims", "job_duration_sec"),
        ("refresh_marketing_dims", "job_failure"),
    ]


def generate_scenario(
    scenario_id: int,
    output_dir: Path,
    seed: int = 42,
) -> Path:
    """Generate a single scenario's SQLite DB, JSONL logs, and ground_truth.json."""
    spec: ScenarioSpec = SCENARIOS[scenario_id]
    rng = np.random.default_rng(seed + scenario_id * 1000)

    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / "platform.db"
    logs_dir = output_dir / "logs"
    if logs_dir.exists():
        shutil.rmtree(logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)

    if db_path.exists():
        db_path.unlink()

    start_time = BASE_END_TIME - timedelta(minutes=TOTAL_MINUTES - 1)
    timestamps = [start_time + timedelta(minutes=i) for i in range(TOTAL_MINUTES)]
    ts_strs = [_iso(dt) for dt in timestamps]
    diurnal = np.array([_diurnal_factor(dt) for dt in timestamps], dtype=np.float64)

    onset_dt = spec.onset_ts
    onset_idx = int((onset_dt - start_time).total_seconds() // 60)
    t_since = np.maximum(0, np.arange(TOTAL_MINUTES) - onset_idx)
    active = np.arange(TOTAL_MINUTES) >= onset_idx

    # Build baseline arrays
    series: dict[tuple[str, str], np.ndarray] = {}

    base_rows = 1200.0 * diurnal + rng.normal(0.0, 28.0, TOTAL_MINUTES)
    base_rows = np.clip(base_rows, 350.0, None)

    series[("source_api", "row_count")] = base_rows.copy()
    series[("orders_raw", "row_count")] = base_rows + rng.normal(0.0, 8.0, TOTAL_MINUTES)
    series[("orders_raw", "kafka_consumer_lag")] = np.clip(
        45.0 + 18.0 * diurnal + rng.normal(0.0, 8.0, TOTAL_MINUTES), 5.0, None
    )
    series[("orders_raw_p0", "kafka_partition_lag")] = np.clip(
        11.0 + 4.0 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 0.0, None
    )
    series[("orders_raw_p1", "kafka_partition_lag")] = np.clip(
        12.0 + 4.5 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 0.0, None
    )
    series[("orders_raw_p2", "kafka_partition_lag")] = np.clip(
        11.5 + 4.2 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 0.0, None
    )
    series[("orders_raw_p3", "kafka_partition_lag")] = np.clip(
        10.5 + 4.0 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 0.0, None
    )
    series[("orders_raw", "freshness_lag_sec")] = np.clip(
        24.0 + 6.0 * diurnal + rng.normal(0.0, 3.0, TOTAL_MINUTES), 5.0, None
    )

    series[("ingest_orders", "job_duration_sec")] = np.clip(
        38.0 + 7.0 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 15.0, None
    )
    series[("ingest_orders", "job_failure")] = np.zeros(TOTAL_MINUTES)

    series[("stg_orders", "row_count")] = series[("orders_raw", "row_count")] * 0.995 + rng.normal(
        0.0, 5.0, TOTAL_MINUTES
    )
    series[("stg_orders", "null_rate_customer_id")] = np.clip(
        0.004 + rng.normal(0.0, 0.0012, TOTAL_MINUTES), 0.0, 0.02
    )
    series[("stg_orders", "null_rate_order_id")] = np.clip(
        0.0005 + rng.normal(0.0, 0.0002, TOTAL_MINUTES), 0.0, 0.005
    )
    series[("stg_orders", "null_rate_amount")] = np.clip(
        0.002 + rng.normal(0.0, 0.0006, TOTAL_MINUTES), 0.0, 0.01
    )
    series[("stg_orders", "freshness_lag_sec")] = np.clip(
        52.0 + 10.0 * diurnal + rng.normal(0.0, 4.0, TOTAL_MINUTES), 15.0, None
    )

    series[("transform_orders", "job_duration_sec")] = np.clip(
        64.0 + 12.0 * diurnal + rng.normal(0.0, 3.5, TOTAL_MINUTES), 25.0, None
    )
    series[("transform_orders", "job_failure")] = np.zeros(TOTAL_MINUTES)

    series[("fct_orders", "row_count")] = series[("stg_orders", "row_count")] * 0.99 + rng.normal(
        0.0, 5.0, TOTAL_MINUTES
    )
    series[("fct_orders", "duplicate_rate")] = np.clip(
        0.002 + rng.normal(0.0, 0.0008, TOTAL_MINUTES), 0.0, 0.01
    )
    series[("fct_orders", "freshness_lag_sec")] = np.clip(
        95.0 + 14.0 * diurnal + rng.normal(0.0, 5.0, TOTAL_MINUTES), 30.0, None
    )

    series[("build_revenue_mart", "job_duration_sec")] = np.clip(
        46.0 + 8.0 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 20.0, None
    )
    series[("build_revenue_mart", "job_failure")] = np.zeros(TOTAL_MINUTES)

    series[("mart_revenue_daily", "row_count")] = series[("fct_orders", "row_count")].copy()
    series[("mart_revenue_daily", "revenue_usd")] = (
        series[("fct_orders", "row_count")] * 48.5 + rng.normal(0.0, 900.0, TOTAL_MINUTES)
    )
    series[("mart_revenue_daily", "freshness_lag_sec")] = np.clip(
        130.0 + 16.0 * diurnal + rng.normal(0.0, 6.0, TOTAL_MINUTES), 45.0, None
    )

    series[("warehouse", "warehouse_cpu_pct")] = np.clip(
        32.0 + 12.0 * diurnal + rng.normal(0.0, 3.2, TOTAL_MINUTES), 10.0, 82.0
    )
    series[("warehouse", "query_queue_depth")] = np.clip(
        np.round(1.0 + 1.2 * diurnal + rng.normal(0.0, 0.7, TOTAL_MINUTES)), 0.0, 6.0
    )

    # Sibling unrelated pipeline
    series[("sync_inventory", "job_duration_sec")] = np.clip(
        29.0 + 4.0 * diurnal + rng.normal(0.0, 2.0, TOTAL_MINUTES), 10.0, None
    )
    series[("sync_inventory", "job_failure")] = np.zeros(TOTAL_MINUTES)
    series[("dim_inventory", "row_count")] = np.clip(
        420.0 + 40.0 * diurnal + rng.normal(0.0, 12.0, TOTAL_MINUTES), 200.0, None
    )
    series[("dim_inventory", "duplicate_rate")] = np.clip(
        0.001 + rng.normal(0.0, 0.0004, TOTAL_MINUTES), 0.0, 0.005
    )
    series[("dim_inventory", "freshness_lag_sec")] = np.clip(
        40.0 + 5.0 * diurnal + rng.normal(0.0, 3.0, TOTAL_MINUTES), 10.0, None
    )
    series[("refresh_marketing_dims", "job_duration_sec")] = np.clip(
        22.0 + 3.0 * diurnal + rng.normal(0.0, 1.5, TOTAL_MINUTES), 8.0, None
    )
    series[("refresh_marketing_dims", "job_failure")] = np.zeros(TOTAL_MINUTES)

    # Harmless historical 2-minute transient blip 2 days ago (so detector ignores old resolved blips)
    blip_idx = TOTAL_MINUTES - 2 * 1440
    series[("orders_raw", "kafka_consumer_lag")][blip_idx : blip_idx + 2] += 110.0

    # Baseline red herring change events (present in all scenarios)
    change_events: list[tuple[str, str, str, str, str, str]] = [
        (
            _iso(onset_dt - timedelta(hours=18)),
            "deploy",
            "sync_inventory",
            "dev.patel",
            "Routine dependency bump on inventory sync connector",
            "v1.9.3",
        ),
        (
            _iso(onset_dt - timedelta(hours=9)),
            "config",
            "refresh_marketing_dims",
            "sara.kim",
            "Adjusted log verbosity for campaign dimension refresh",
            "cfg-412",
        ),
        (
            _iso(onset_dt - timedelta(days=3, hours=4)),
            "deploy",
            "build_revenue_mart",
            "alice.chen",
            "Added currency rounding comment in revenue mart SQL",
            "v3.1.0",
        ),
    ]

    schema_history: list[tuple[str, str, str, str, str, str]] = [
        (
            _iso(start_time + timedelta(days=1, hours=6)),
            "dim_inventory",
            "warehouse_region",
            "added",
            "none",
            "string",
        ),
        (
            _iso(start_time + timedelta(days=2, hours=12)),
            "stg_orders",
            "promo_code",
            "added",
            "none",
            "string",
        ),
    ]

    # Scenario-specific fault injection
    scenario_logs: list[dict[str, Any]] = []

    if scenario_id == 1:
        # 1. Upstream schema drift: customer_id -> cust_id
        ramp = np.clip(t_since / 4.0, 0.0, 1.0)
        series[("stg_orders", "null_rate_customer_id")] = np.where(
            active,
            np.clip(0.985 * ramp + rng.normal(0.0, 0.005, TOTAL_MINUTES), 0.0, 1.0),
            series[("stg_orders", "null_rate_customer_id")],
        )
        # Valid customer-attributed revenue in mart drops sharply because null customer_id rows fail inner customer join
        series[("mart_revenue_daily", "row_count")] = np.where(
            active,
            np.clip(series[("fct_orders", "row_count")] * (1.0 - 0.88 * ramp), 40.0, None),
            series[("mart_revenue_daily", "row_count")],
        )
        series[("mart_revenue_daily", "revenue_usd")] = np.where(
            active,
            np.clip(series[("mart_revenue_daily", "row_count")] * 48.5, 1500.0, None),
            series[("mart_revenue_daily", "revenue_usd")],
        )
        change_events.append(
            (
                _iso(onset_dt - timedelta(minutes=3)),
                "schema_change",
                "source_api",
                "partner-orders-team",
                "Upstream payload v4.2 renamed field 'customer_id' -> 'cust_id'",
                "payload-v4.2",
            )
        )
        schema_history.extend(
            [
                (_iso(onset_dt - timedelta(minutes=3)), "orders_raw", "cust_id", "added", "none", "string"),
                (_iso(onset_dt - timedelta(minutes=2)), "stg_orders", "customer_id", "missing_in_source", "string", "null"),
            ]
        )
        for offset in [0, 5, 25, 60, 120]:
            t = onset_dt + timedelta(minutes=offset)
            scenario_logs.extend(
                [
                    {
                        "ts": _iso(t),
                        "level": "WARN",
                        "component": "source_api",
                        "message": "Emitting schema v4.2 events with key 'cust_id' (legacy 'customer_id' deprecated)",
                        "trace": {"trace_id": f"tr-src-{offset}", "schema_version": "4.2"},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=30)),
                        "level": "ERROR",
                        "component": "stg_orders",
                        "message": "Field 'customer_id' missing in 99.1% of incoming orders_raw messages; mapped to NULL",
                        "trace": {"trace_id": f"tr-stg-{offset}", "column": "customer_id"},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=50)),
                        "level": "WARN",
                        "component": "mart_revenue_daily",
                        "message": "Filtered out 88% of fct_orders rows due to NULL customer_id join key",
                        "trace": {"trace_id": f"tr-mart-{offset}", "dropped_pct": 88.0},
                    },
                ]
            )

    elif scenario_id == 2:
        # 2. Bad deploy transform_orders v2.4.1 introduces join fan-out
        fanout = np.where(active, 1.85 + rng.normal(0.0, 0.04, TOTAL_MINUTES), 1.0)
        series[("fct_orders", "duplicate_rate")] = np.where(
            active,
            np.clip(0.46 + rng.normal(0.0, 0.015, TOTAL_MINUTES), 0.35, 0.55),
            series[("fct_orders", "duplicate_rate")],
        )
        series[("fct_orders", "row_count")] = series[("stg_orders", "row_count")] * fanout
        series[("mart_revenue_daily", "row_count")] = series[("fct_orders", "row_count")].copy()
        series[("mart_revenue_daily", "revenue_usd")] = (
            series[("fct_orders", "row_count")] * 48.5 + rng.normal(0.0, 900.0, TOTAL_MINUTES)
        )
        change_events.append(
            (
                _iso(onset_dt - timedelta(minutes=4)),
                "deploy",
                "transform_orders",
                "alice.chen",
                "Deployed transform_orders v2.4.1: refactored customer tier lookup join",
                "v2.4.1",
            )
        )
        for offset in [0, 10, 35, 80, 140]:
            t = onset_dt + timedelta(minutes=offset)
            scenario_logs.extend(
                [
                    {
                        "ts": _iso(t),
                        "level": "INFO",
                        "component": "transform_orders",
                        "message": "Running transform_orders version=v2.4.1 with loyalty_tier_lookup join",
                        "trace": {"trace_id": f"tr-tx-{offset}", "version": "v2.4.1"},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=25)),
                        "level": "WARN",
                        "component": "fct_orders",
                        "message": "Join cardinality expansion detected: rows_out/rows_in=1.85x, duplicate order_id rate=46%",
                        "trace": {"trace_id": f"tr-fct-{offset}", "fanout": 1.85},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=45)),
                        "level": "WARN",
                        "component": "mart_revenue_daily",
                        "message": "Daily revenue total +85% above rolling 7d hour baseline without upstream order volume increase",
                        "trace": {"trace_id": f"tr-rev-{offset}", "multiplier": 1.85},
                    },
                ]
            )

    elif scenario_id == 3:
        # 3. Kafka partition skew / hot partition on partition 2
        lag_growth = np.where(active, 180.0 + t_since * 235.0 + rng.normal(0.0, 45.0, TOTAL_MINUTES), 0.0)
        series[("orders_raw_p2", "kafka_partition_lag")] = np.where(
            active, np.clip(lag_growth, 20.0, None), series[("orders_raw_p2", "kafka_partition_lag")]
        )
        series[("orders_raw", "kafka_consumer_lag")] = (
            series[("orders_raw_p0", "kafka_partition_lag")]
            + series[("orders_raw_p1", "kafka_partition_lag")]
            + series[("orders_raw_p2", "kafka_partition_lag")]
            + series[("orders_raw_p3", "kafka_partition_lag")]
        )
        freshness_bump = np.where(active, 140.0 + t_since * 6.5, 0.0)
        series[("orders_raw", "freshness_lag_sec")] += freshness_bump
        series[("stg_orders", "freshness_lag_sec")] += freshness_bump * 0.95
        series[("fct_orders", "freshness_lag_sec")] += freshness_bump * 0.90
        series[("mart_revenue_daily", "freshness_lag_sec")] += freshness_bump * 0.88
        for offset in [2, 20, 60, 120, 170]:
            t = onset_dt + timedelta(minutes=offset)
            scenario_logs.extend(
                [
                    {
                        "ts": _iso(t),
                        "level": "WARN",
                        "component": "orders_raw",
                        "message": f"Hot partition skew on partition=2 (key=merch_9918): p2_lag={int(180 + offset * 235)}, p0/p1/p3 lag < 25",
                        "trace": {"trace_id": f"tr-kfk-{offset}", "partition": 2, "hot_key": "merch_9918"},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=20)),
                        "level": "ERROR",
                        "component": "mart_revenue_daily",
                        "message": "Freshness SLA breached (>600s) due to delayed partition 2 consumption",
                        "trace": {"trace_id": f"tr-sla-{offset}", "sla_sec": 600},
                    },
                ]
            )

    elif scenario_id == 4:
        # 4. Upstream source outage/delay: row_count drops near 0, no job errors, no internal changes
        drop_factor = np.where(active, 0.015, 1.0)
        series[("source_api", "row_count")] = np.where(
            active, np.clip(18.0 + rng.normal(0.0, 4.0, TOTAL_MINUTES), 0.0, 40.0), series[("source_api", "row_count")]
        )
        series[("orders_raw", "row_count")] = np.where(
            active, np.clip(series[("source_api", "row_count")] + rng.normal(0.0, 2.0, TOTAL_MINUTES), 0.0, None), series[("orders_raw", "row_count")]
        )
        series[("stg_orders", "row_count")] = np.where(
            active, np.clip(series[("orders_raw", "row_count")], 0.0, None), series[("stg_orders", "row_count")]
        )
        series[("fct_orders", "row_count")] = np.where(
            active, np.clip(series[("stg_orders", "row_count")], 0.0, None), series[("fct_orders", "row_count")]
        )
        series[("mart_revenue_daily", "row_count")] = series[("fct_orders", "row_count")].copy()
        series[("mart_revenue_daily", "revenue_usd")] = np.where(
            active,
            series[("fct_orders", "row_count")] * 48.5,
            series[("mart_revenue_daily", "revenue_usd")],
        )
        # Note: NO internal changes injected!
        for offset in [0, 15, 45, 90, 130]:
            t = onset_dt + timedelta(minutes=offset)
            scenario_logs.extend(
                [
                    {
                        "ts": _iso(t),
                        "level": "ERROR",
                        "component": "source_api",
                        "message": "External partner feed returned 503 Service Unavailable / 0-byte payload; upstream outage ongoing",
                        "trace": {"trace_id": f"tr-ext-{offset}", "http_status": 503},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=15)),
                        "level": "INFO",
                        "component": "ingest_orders",
                        "message": "Batch completed cleanly with 0 errors; received only ~18 records from orders_raw",
                        "trace": {"trace_id": f"tr-ing-{offset}", "errors": 0},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=30)),
                        "level": "INFO",
                        "component": "transform_orders",
                        "message": "Job succeeded with 0 errors; low input row volume propagated from stg_orders",
                        "trace": {"trace_id": f"tr-tx-{offset}", "errors": 0},
                    },
                ]
            )

    elif scenario_id == 5:
        # 5. Warehouse resource contention: CPU + queue depth storm slows all jobs
        series[("warehouse", "warehouse_cpu_pct")] = np.where(
            active,
            np.clip(95.5 + rng.normal(0.0, 2.0, TOTAL_MINUTES), 88.0, 99.8),
            series[("warehouse", "warehouse_cpu_pct")],
        )
        series[("warehouse", "query_queue_depth")] = np.where(
            active,
            np.clip(np.round(28.0 + rng.normal(0.0, 3.5, TOTAL_MINUTES)), 18.0, 42.0),
            series[("warehouse", "query_queue_depth")],
        )
        mult = np.where(active, 3.6 + rng.normal(0.0, 0.25, TOTAL_MINUTES), 1.0)
        for job_name in [
            "ingest_orders",
            "transform_orders",
            "build_revenue_mart",
            "sync_inventory",
            "refresh_marketing_dims",
        ]:
            series[(job_name, "job_duration_sec")] = series[(job_name, "job_duration_sec")] * mult
        series[("stg_orders", "freshness_lag_sec")] += np.where(active, 320.0, 0.0)
        series[("fct_orders", "freshness_lag_sec")] += np.where(active, 450.0, 0.0)
        series[("mart_revenue_daily", "freshness_lag_sec")] += np.where(active, 560.0, 0.0)
        change_events.append(
            (
                _iso(onset_dt - timedelta(minutes=2)),
                "infra",
                "warehouse",
                "bi_adhoc_runner",
                "Ad-hoc full-history analytical backfill launched on shared warehouse cluster",
                "adhoc-storm-01",
            )
        )
        for offset in [1, 15, 45, 95, 140]:
            t = onset_dt + timedelta(minutes=offset)
            scenario_logs.extend(
                [
                    {
                        "ts": _iso(t),
                        "level": "WARN",
                        "component": "warehouse",
                        "message": "Compute saturation: CPU 96%, 28 concurrent ad-hoc queries queued by user=bi_adhoc_runner",
                        "trace": {"trace_id": f"tr-wh-{offset}", "queue_depth": 28},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=20)),
                        "level": "WARN",
                        "component": "transform_orders",
                        "message": "Query queued for 145s waiting for warehouse slot before execution",
                        "trace": {"trace_id": f"tr-tx-{offset}", "queue_wait_sec": 145},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=35)),
                        "level": "WARN",
                        "component": "sync_inventory",
                        "message": "Unrelated job sync_inventory slowed 3.5x due to shared warehouse slot contention",
                        "trace": {"trace_id": f"tr-inv-{offset}", "queue_wait_sec": 92},
                    },
                ]
            )

    elif scenario_id == 6:
        # 6. Ambiguous case: two overlapping weak signals (minor config + mild fluctuating lag)
        wave_weak = np.where(active, np.maximum(0.0, np.sin(t_since / 6.0)) * 55.0 + 35.0, 0.0)
        series[("orders_raw", "kafka_consumer_lag")] += wave_weak
        series[("orders_raw_p1", "kafka_partition_lag")] += wave_weak * 0.45
        series[("orders_raw_p2", "kafka_partition_lag")] += wave_weak * 0.55
        series[("orders_raw", "freshness_lag_sec")] += np.where(active, 52.0 + rng.normal(0.0, 8.0, TOTAL_MINUTES), 0.0)
        series[("transform_orders", "job_duration_sec")] += np.where(active, 24.0 + rng.normal(0.0, 4.0, TOTAL_MINUTES), 0.0)
        series[("warehouse", "warehouse_cpu_pct")] = np.where(
            active,
            np.clip(series[("warehouse", "warehouse_cpu_pct")] + 18.0, 15.0, 76.0),
            series[("warehouse", "warehouse_cpu_pct")],
        )
        change_events.append(
            (
                _iso(onset_dt - timedelta(minutes=8)),
                "config",
                "transform_orders",
                "bob.martinez",
                "Adjusted micro-batch size from 5000 to 4500 for memory tuning",
                "cfg-882",
            )
        )
        for offset in [5, 45, 100]:
            t = onset_dt + timedelta(minutes=offset)
            scenario_logs.extend(
                [
                    {
                        "ts": _iso(t),
                        "level": "INFO",
                        "component": "orders_raw",
                        "message": "Minor transient consumer group rebalance; lag oscillating mildly",
                        "trace": {"trace_id": f"tr-amb-kfk-{offset}"},
                    },
                    {
                        "ts": _iso(t + timedelta(seconds=20)),
                        "level": "INFO",
                        "component": "transform_orders",
                        "message": "Config cfg-882 active (batch_size=4500); slightly elevated micro-batch latency",
                        "trace": {"trace_id": f"tr-amb-tx-{offset}"},
                    },
                ]
            )

    # Recompute aggregate orders_raw kafka_partition_lag as max across p0..p3
    series[("orders_raw", "kafka_partition_lag")] = np.maximum.reduce(
        [
            series[("orders_raw_p0", "kafka_partition_lag")],
            series[("orders_raw_p1", "kafka_partition_lag")],
            series[("orders_raw_p2", "kafka_partition_lag")],
            series[("orders_raw_p3", "kafka_partition_lag")],
        ]
    )

    # Build job_runs every 15 minutes over the 7 days
    job_runs: list[tuple[str, str, str, str, str, int, int]] = []
    jobs = [
        ("ingest_orders", "orders_raw", "stg_orders"),
        ("transform_orders", "stg_orders", "fct_orders"),
        ("build_revenue_mart", "fct_orders", "mart_revenue_daily"),
        ("sync_inventory", "dim_inventory", "dim_inventory"),
        ("refresh_marketing_dims", "dim_inventory", "dim_inventory"),
    ]
    run_counter = 1
    for idx in range(0, TOTAL_MINUTES, 15):
        run_start = timestamps[idx]
        for job_name, in_comp, out_comp in jobs:
            dur = float(series[(job_name, "job_duration_sec")][idx])
            fail = float(series[(job_name, "job_failure")][idx]) >= 0.5
            run_end = run_start + timedelta(seconds=round(dur))
            if (in_comp, "row_count") in series:
                rows_in = int(round(series[(in_comp, "row_count")][idx] * 15))
            else:
                rows_in = int(round(400 * 15))
            if (out_comp, "row_count") in series:
                rows_out = int(round(series[(out_comp, "row_count")][idx] * 15))
            else:
                rows_out = rows_in
            status = "FAILED" if fail else "SUCCESS"
            job_runs.append(
                (
                    f"run_{run_counter:06d}",
                    job_name,
                    _iso(run_start),
                    _iso(run_end),
                    status,
                    max(0, rows_in),
                    max(0, rows_out),
                )
            )
            run_counter += 1

    # Write SQLite DB
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=OFF;")
        conn.execute("PRAGMA synchronous=OFF;")
        _create_schema(conn)

        metric_rows: list[tuple[str, str, str, float]] = []
        for (comp, metric), arr in series.items():
            rounded = np.round(arr, 4).tolist()
            metric_rows.extend((ts_strs[i], comp, metric, rounded[i]) for i in range(TOTAL_MINUTES))

        conn.executemany(
            "INSERT INTO metrics_timeseries(ts, component, metric, value) VALUES (?, ?, ?, ?)",
            metric_rows,
        )
        conn.executemany(
            "INSERT INTO job_runs(run_id, job, start, end, status, rows_in, rows_out) VALUES (?, ?, ?, ?, ?, ?, ?)",
            job_runs,
        )
        conn.executemany(
            "INSERT INTO change_events(ts, type, component, author, description, version) VALUES (?, ?, ?, ?, ?, ?)",
            change_events,
        )
        conn.executemany(
            'INSERT INTO schema_history(ts, "table", "column", change, old_type, new_type) VALUES (?, ?, ?, ?, ?, ?)',
            schema_history,
        )
        conn.executemany(
            "INSERT INTO lineage_edges(upstream, downstream) VALUES (?, ?)",
            LINEAGE_EDGES,
        )
        conn.commit()
    finally:
        conn.close()

    # Build structured JSONL logs per component (normal periodic logs + benign red herring warnings + scenario logs)
    logs_by_comp: dict[str, list[dict[str, Any]]] = {
        comp: []
        for comp in [
            "source_api",
            "orders_raw",
            "ingest_orders",
            "stg_orders",
            "transform_orders",
            "fct_orders",
            "build_revenue_mart",
            "mart_revenue_daily",
            "warehouse",
            "sync_inventory",
            "refresh_marketing_dims",
        ]
    }
    # Periodic normal INFO + harmless red herring WARN logs over last 24h
    last_24h_start = BASE_END_TIME - timedelta(hours=24)
    for h in range(24):
        t = last_24h_start + timedelta(hours=h)
        logs_by_comp["ingest_orders"].append(
            {
                "ts": _iso(t),
                "level": "INFO",
                "component": "ingest_orders",
                "message": "Checkpoint committed cleanly for orders_raw consumer group",
                "trace": {"trace_id": f"tr-hb-ing-{h}"},
            }
        )
        logs_by_comp["transform_orders"].append(
            {
                "ts": _iso(t + timedelta(minutes=2)),
                "level": "INFO",
                "component": "transform_orders",
                "message": "Micro-batch transformation completed within nominal latency bounds",
                "trace": {"trace_id": f"tr-hb-tx-{h}"},
            }
        )
        if h in (5, 14):
            logs_by_comp["sync_inventory"].append(
                {
                    "ts": _iso(t + timedelta(minutes=11)),
                    "level": "WARN",
                    "component": "sync_inventory",
                    "message": "Benign retry on transient DNS lookup succeeded on attempt 2",
                    "trace": {"trace_id": f"tr-rh-inv-{h}"},
                }
            )
            logs_by_comp["warehouse"].append(
                {
                    "ts": _iso(t + timedelta(minutes=20)),
                    "level": "WARN",
                    "component": "warehouse",
                    "message": "Metadata stats auto-vacuum ran for 4s (harmless maintenance)",
                    "trace": {"trace_id": f"tr-rh-wh-{h}"},
                }
            )

    for entry in scenario_logs:
        comp = entry["component"]
        logs_by_comp.setdefault(comp, []).append(entry)

    for comp, entries in logs_by_comp.items():
        entries.sort(key=lambda x: x["ts"])
        log_file = logs_dir / f"{comp}.jsonl"
        with log_file.open("w", encoding="utf-8") as f:
            for item in entries:
                f.write(json.dumps(item) + "\n")

    # Write ground_truth.json
    gt = {
        "scenario_id": spec.scenario_id,
        "name": spec.name,
        "slug": spec.slug,
        "root_cause": spec.root_cause_description,
        "component": spec.root_cause_component,
        "acceptable_components": spec.acceptable_components,
        "time": _iso(spec.onset_ts),
        "category": spec.category,
        "expected_confidence_label": spec.expected_confidence_label,
    }
    (output_dir / "ground_truth.json").write_text(json.dumps(gt, indent=2), encoding="utf-8")
    return db_path


def generate_all(default_scenario: int = 1, seed: int = 42) -> None:
    """Generate all 6 scenarios under data/scenarios/ and mirror default to data/platform.db."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for sid in sorted(SCENARIOS):
        generate_scenario(sid, SCENARIOS_DIR / f"scenario_{sid}", seed=seed)

    # Mirror the default scenario into data/platform.db and data/logs/
    src_dir = SCENARIOS_DIR / f"scenario_{default_scenario}"
    shutil.copy2(src_dir / "platform.db", DEFAULT_DB_PATH)
    if LOGS_DIR.exists():
        shutil.rmtree(LOGS_DIR)
    shutil.copytree(src_dir / "logs", LOGS_DIR)
    shutil.copy2(src_dir / "ground_truth.json", DATA_DIR / "ground_truth.json")
