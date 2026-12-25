"""Seeded custom unseen anomaly generator and healthy-window negative control."""

from __future__ import annotations

import json
import math
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from pulserca.platform_sim.generator import _baseline_series_specs, _create_schema, _diurnal_factor, _iso
from pulserca.platform_sim.scenarios import BASE_END_TIME, LINEAGE_EDGES, TOTAL_MINUTES


CUSTOM_CATEGORIES = [
    "schema_drift",
    "code_deploy_config",
    "kafka_skew",
    "upstream_data",
    "infra_resource",
    "ambiguous",
]


def _base_healthy_platform(
    rng: np.random.Generator,
    start_time: datetime,
    ts_strs: list[str],
    diurnal: np.ndarray,
) -> tuple[
    dict[tuple[str, str], np.ndarray],
    list[tuple[str, str, str, str, str, str]],
    list[tuple[str, str, str, str, str, str]],
    list[dict[str, Any]],
]:
    series: dict[tuple[str, str], np.ndarray] = {}
    base_rows = np.clip(1200.0 * diurnal + rng.normal(0.0, 28.0, TOTAL_MINUTES), 350.0, None)

    series[("source_api", "row_count")] = base_rows.copy()
    series[("orders_raw", "row_count")] = base_rows + rng.normal(0.0, 8.0, TOTAL_MINUTES)
    series[("orders_raw", "kafka_consumer_lag")] = np.clip(45.0 + 18.0 * diurnal + rng.normal(0.0, 8.0, TOTAL_MINUTES), 5.0, None)
    for p in range(4):
        series[(f"orders_raw_p{p}", "kafka_partition_lag")] = np.clip(
            11.0 + 4.0 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 0.0, None
        )
    series[("orders_raw", "freshness_lag_sec")] = np.clip(24.0 + 6.0 * diurnal + rng.normal(0.0, 3.0, TOTAL_MINUTES), 5.0, None)
    series[("ingest_orders", "job_duration_sec")] = np.clip(38.0 + 7.0 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 15.0, None)
    series[("ingest_orders", "job_failure")] = np.zeros(TOTAL_MINUTES)
    series[("stg_orders", "row_count")] = series[("orders_raw", "row_count")] * 0.995 + rng.normal(0.0, 5.0, TOTAL_MINUTES)
    series[("stg_orders", "null_rate_customer_id")] = np.clip(0.004 + rng.normal(0.0, 0.0012, TOTAL_MINUTES), 0.0, 0.02)
    series[("stg_orders", "null_rate_order_id")] = np.clip(0.0005 + rng.normal(0.0, 0.0002, TOTAL_MINUTES), 0.0, 0.005)
    series[("stg_orders", "null_rate_amount")] = np.clip(0.002 + rng.normal(0.0, 0.0006, TOTAL_MINUTES), 0.0, 0.01)
    series[("stg_orders", "freshness_lag_sec")] = np.clip(52.0 + 10.0 * diurnal + rng.normal(0.0, 4.0, TOTAL_MINUTES), 15.0, None)
    series[("transform_orders", "job_duration_sec")] = np.clip(64.0 + 12.0 * diurnal + rng.normal(0.0, 3.5, TOTAL_MINUTES), 25.0, None)
    series[("transform_orders", "job_failure")] = np.zeros(TOTAL_MINUTES)
    series[("fct_orders", "row_count")] = series[("stg_orders", "row_count")] * 0.99 + rng.normal(0.0, 5.0, TOTAL_MINUTES)
    series[("fct_orders", "duplicate_rate")] = np.clip(0.002 + rng.normal(0.0, 0.0008, TOTAL_MINUTES), 0.0, 0.01)
    series[("fct_orders", "freshness_lag_sec")] = np.clip(95.0 + 14.0 * diurnal + rng.normal(0.0, 5.0, TOTAL_MINUTES), 30.0, None)
    series[("build_revenue_mart", "job_duration_sec")] = np.clip(46.0 + 8.0 * diurnal + rng.normal(0.0, 2.5, TOTAL_MINUTES), 20.0, None)
    series[("build_revenue_mart", "job_failure")] = np.zeros(TOTAL_MINUTES)
    series[("mart_revenue_daily", "row_count")] = series[("fct_orders", "row_count")].copy()
    series[("mart_revenue_daily", "revenue_usd")] = series[("fct_orders", "row_count")] * 48.5 + rng.normal(0.0, 900.0, TOTAL_MINUTES)
    series[("mart_revenue_daily", "freshness_lag_sec")] = np.clip(130.0 + 16.0 * diurnal + rng.normal(0.0, 6.0, TOTAL_MINUTES), 45.0, None)
    series[("warehouse", "warehouse_cpu_pct")] = np.clip(32.0 + 12.0 * diurnal + rng.normal(0.0, 3.2, TOTAL_MINUTES), 10.0, 82.0)
    series[("warehouse", "query_queue_depth")] = np.clip(np.round(1.0 + 1.2 * diurnal + rng.normal(0.0, 0.7, TOTAL_MINUTES)), 0.0, 6.0)
    series[("sync_inventory", "job_duration_sec")] = np.clip(29.0 + 4.0 * diurnal + rng.normal(0.0, 2.0, TOTAL_MINUTES), 10.0, None)
    series[("sync_inventory", "job_failure")] = np.zeros(TOTAL_MINUTES)
    series[("dim_inventory", "row_count")] = np.clip(420.0 + 40.0 * diurnal + rng.normal(0.0, 12.0, TOTAL_MINUTES), 200.0, None)
    series[("dim_inventory", "duplicate_rate")] = np.clip(0.001 + rng.normal(0.0, 0.0004, TOTAL_MINUTES), 0.0, 0.005)
    series[("dim_inventory", "freshness_lag_sec")] = np.clip(40.0 + 5.0 * diurnal + rng.normal(0.0, 3.0, TOTAL_MINUTES), 10.0, None)
    series[("refresh_marketing_dims", "job_duration_sec")] = np.clip(22.0 + 3.0 * diurnal + rng.normal(0.0, 1.5, TOTAL_MINUTES), 8.0, None)
    series[("refresh_marketing_dims", "job_failure")] = np.zeros(TOTAL_MINUTES)

    # 2 random harmless red herrings (unrelated past deploys + benign log warnings)
    rh_h1 = int(rng.integers(10, 36))
    rh_h2 = int(rng.integers(6, 20))
    rh_comp1 = str(rng.choice(["sync_inventory", "refresh_marketing_dims"]))
    rh_comp2 = str(rng.choice(["dim_inventory", "build_revenue_mart"]))
    change_events = [
        (
            _iso(BASE_END_TIME - timedelta(hours=rh_h1)),
            "deploy",
            rh_comp1,
            "dev.patel",
            f"Routine dependency patch on {rh_comp1}",
            f"v1.{int(rng.integers(1, 9))}.{int(rng.integers(0, 9))}",
        ),
        (
            _iso(BASE_END_TIME - timedelta(hours=rh_h2)),
            "config",
            rh_comp2,
            "sara.kim",
            f"Harmless log rotation config update on {rh_comp2}",
            f"cfg-{int(rng.integers(100, 999))}",
        ),
    ]
    schema_history = [
        (_iso(start_time + timedelta(days=1, hours=5)), "dim_inventory", "warehouse_region", "added", "none", "string"),
    ]
    logs = [
        {
            "ts": _iso(BASE_END_TIME - timedelta(hours=2, minutes=int(rng.integers(5, 50)))),
            "level": "WARN",
            "component": "sync_inventory",
            "message": "Benign retry on transient DNS lookup succeeded on attempt 2",
            "trace": {"trace_id": "tr-rh-1"},
        },
        {
            "ts": _iso(BASE_END_TIME - timedelta(hours=4, minutes=int(rng.integers(5, 50)))),
            "level": "WARN",
            "component": "warehouse",
            "message": "Metadata stats auto-vacuum ran for 3s (harmless maintenance)",
            "trace": {"trace_id": "tr-rh-2"},
        },
    ]
    # Brief resolved 2-min blip 24-48h ago (not an active incident)
    blip_idx = TOTAL_MINUTES - int(rng.integers(1500, 3000))
    series[("orders_raw", "kafka_consumer_lag")][blip_idx : blip_idx + 2] += 95.0

    return series, change_events, schema_history, logs


def _write_platform_files(
    output_dir: Path,
    timestamps: list[datetime],
    ts_strs: list[str],
    series: dict[tuple[str, str], np.ndarray],
    change_events: list[tuple[str, str, str, str, str, str]],
    schema_history: list[tuple[str, str, str, str, str, str]],
    extra_logs: list[dict[str, Any]],
    ground_truth: dict[str, Any] | None,
) -> tuple[Path, Path]:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / "platform.db"
    logs_dir = output_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    series[("orders_raw", "kafka_partition_lag")] = np.maximum.reduce(
        [series[(f"orders_raw_p{p}", "kafka_partition_lag")] for p in range(4)]
    )

    jobs = [
        ("ingest_orders", "orders_raw", "stg_orders"),
        ("transform_orders", "stg_orders", "fct_orders"),
        ("build_revenue_mart", "fct_orders", "mart_revenue_daily"),
        ("sync_inventory", "dim_inventory", "dim_inventory"),
        ("refresh_marketing_dims", "dim_inventory", "dim_inventory"),
    ]
    job_runs: list[tuple[str, str, str, str, str, int, int]] = []
    run_counter = 1
    for idx in range(0, TOTAL_MINUTES, 15):
        run_start = timestamps[idx]
        for job_name, in_comp, out_comp in jobs:
            dur = float(series[(job_name, "job_duration_sec")][idx])
            fail = float(series[(job_name, "job_failure")][idx]) >= 0.5
            run_end = run_start + timedelta(seconds=round(dur))
            rows_in = int(round(series[(in_comp, "row_count")][idx] * 15)) if (in_comp, "row_count") in series else 6000
            rows_out = int(round(series[(out_comp, "row_count")][idx] * 15)) if (out_comp, "row_count") in series else rows_in
            job_runs.append(
                (
                    f"run_{run_counter:06d}",
                    job_name,
                    _iso(run_start),
                    _iso(run_end),
                    "FAILED" if fail else "SUCCESS",
                    max(0, rows_in),
                    max(0, rows_out),
                )
            )
            run_counter += 1

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=OFF;")
        conn.execute("PRAGMA synchronous=OFF;")
        _create_schema(conn)
        metric_rows: list[tuple[str, str, str, float]] = []
        for (comp, metric), arr in series.items():
            rounded = np.round(arr, 4).tolist()
            metric_rows.extend((ts_strs[i], comp, metric, rounded[i]) for i in range(TOTAL_MINUTES))
        conn.executemany("INSERT INTO metrics_timeseries(ts, component, metric, value) VALUES (?, ?, ?, ?)", metric_rows)
        conn.executemany("INSERT INTO job_runs(run_id, job, start, end, status, rows_in, rows_out) VALUES (?, ?, ?, ?, ?, ?, ?)", job_runs)
        conn.executemany("INSERT INTO change_events(ts, type, component, author, description, version) VALUES (?, ?, ?, ?, ?, ?)", change_events)
        conn.executemany('INSERT INTO schema_history(ts, "table", "column", change, old_type, new_type) VALUES (?, ?, ?, ?, ?, ?)', schema_history)
        conn.executemany("INSERT INTO lineage_edges(upstream, downstream) VALUES (?, ?)", LINEAGE_EDGES)
        conn.commit()
    finally:
        conn.close()

    logs_by_comp: dict[str, list[dict[str, Any]]] = {
        comp: []
        for comp in [
            "source_api", "orders_raw", "ingest_orders", "stg_orders",
            "transform_orders", "fct_orders", "build_revenue_mart",
            "mart_revenue_daily", "warehouse", "sync_inventory", "refresh_marketing_dims",
        ]
    }
    last_24h = BASE_END_TIME - timedelta(hours=24)
    for h in range(24):
        t = last_24h + timedelta(hours=h)
        logs_by_comp["ingest_orders"].append(
            {"ts": _iso(t), "level": "INFO", "component": "ingest_orders", "message": "Checkpoint committed cleanly", "trace": {"trace_id": f"tr-hb-{h}"}}
        )
    for entry in extra_logs:
        logs_by_comp.setdefault(entry["component"], []).append(entry)
    for comp, entries in logs_by_comp.items():
        entries.sort(key=lambda x: x["ts"])
        with (logs_dir / f"{comp}.jsonl").open("w", encoding="utf-8") as f:
            for item in entries:
                f.write(json.dumps(item) + "\n")

    if ground_truth is not None:
        (output_dir / "ground_truth.json").write_text(json.dumps(ground_truth, indent=2), encoding="utf-8")
    return db_path, logs_dir


def generate_custom_incident(
    output_dir: Path,
    seed: int = 101,
    forced_category: str | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    """Generate a seeded random unseen incident + 2 random red herrings."""
    rng = np.random.default_rng(seed)
    start_time = BASE_END_TIME - timedelta(minutes=TOTAL_MINUTES - 1)
    timestamps = [start_time + timedelta(minutes=i) for i in range(TOTAL_MINUTES)]
    ts_strs = [_iso(dt) for dt in timestamps]
    diurnal = np.array([_diurnal_factor(dt) for dt in timestamps], dtype=np.float64)

    series, change_events, schema_history, logs = _base_healthy_platform(rng, start_time, ts_strs, diurnal)

    category = forced_category or str(rng.choice(CUSTOM_CATEGORIES))
    severity = str(rng.choice(["medium", "high", "critical"]))
    sev_scale = {"medium": 0.8, "high": 1.0, "critical": 1.25}[severity]
    onset_offset = int(rng.integers(90, 200))
    onset_dt = BASE_END_TIME - timedelta(minutes=onset_offset)
    onset_idx = int((onset_dt - start_time).total_seconds() // 60)
    t_since = np.maximum(0, np.arange(TOTAL_MINUTES) - onset_idx)
    active = np.arange(TOTAL_MINUTES) >= onset_idx

    if category == "schema_drift":
        col = str(rng.choice(["customer_id", "order_id", "amount"]))
        new_col = f"{col}_v2"
        ramp = np.clip(t_since / 4.0, 0.0, 1.0)
        null_target = np.clip(0.85 * min(1.0, sev_scale) * ramp + rng.normal(0.0, 0.005, TOTAL_MINUTES), 0.0, 1.0)
        series[("stg_orders", f"null_rate_{col}")] = np.where(active, null_target, series[("stg_orders", f"null_rate_{col}")])
        series[("mart_revenue_daily", "row_count")] = np.where(active, np.clip(series[("fct_orders", "row_count")] * 0.2, 40.0, None), series[("mart_revenue_daily", "row_count")])
        series[("mart_revenue_daily", "revenue_usd")] = np.where(active, series[("mart_revenue_daily", "row_count")] * 48.5, series[("mart_revenue_daily", "revenue_usd")])
        change_events.append((_iso(onset_dt - timedelta(minutes=2)), "schema_change", "source_api", "partner-api", f"Payload renamed '{col}' -> '{new_col}'", f"v{int(rng.integers(3,9))}.0"))
        schema_history.append((_iso(onset_dt - timedelta(minutes=1)), "stg_orders", col, "missing_in_source", "string", "null"))
        logs.append({"ts": _iso(onset_dt), "level": "ERROR", "component": "stg_orders", "message": f"Field '{col}' missing; mapped to NULL", "trace": {"seed": seed}})
        logs.append({"ts": _iso(onset_dt), "level": "WARN", "component": "source_api", "message": f"Emitting schema with renamed '{new_col}'", "trace": {"seed": seed}})
        comp = "source_api"
        acceptable = ["source_api", "stg_orders", "orders_raw"]
        expected_conf = "High"

    elif category == "code_deploy_config":
        ver = f"v2.{int(rng.integers(5,9))}.{int(rng.integers(0,9))}"
        fanout = np.where(active, 1.55 + 0.3 * sev_scale + rng.normal(0.0, 0.04, TOTAL_MINUTES), 1.0)
        series[("fct_orders", "duplicate_rate")] = np.where(active, np.clip(0.35 * sev_scale + rng.normal(0.0, 0.015, TOTAL_MINUTES), 0.2, 0.6), series[("fct_orders", "duplicate_rate")])
        series[("fct_orders", "row_count")] = series[("stg_orders", "row_count")] * fanout
        series[("mart_revenue_daily", "row_count")] = series[("fct_orders", "row_count")].copy()
        series[("mart_revenue_daily", "revenue_usd")] = series[("fct_orders", "row_count")] * 48.5
        change_events.append((_iso(onset_dt - timedelta(minutes=3)), "deploy", "transform_orders", "alice.chen", f"Deployed transform_orders {ver}: refactored join", ver))
        logs.append({"ts": _iso(onset_dt + timedelta(minutes=1)), "level": "WARN", "component": "fct_orders", "message": f"Join cardinality fan-out detected under {ver}, duplicate rate elevated", "trace": {"seed": seed}})
        comp = "transform_orders"
        acceptable = ["transform_orders"]
        expected_conf = "High"

    elif category == "kafka_skew":
        hot_p = int(rng.integers(0, 4))
        lag_growth = np.where(active, 200.0 + t_since * (210.0 * sev_scale), 0.0)
        series[(f"orders_raw_p{hot_p}", "kafka_partition_lag")] = np.where(active, np.clip(lag_growth, 20.0, None), series[(f"orders_raw_p{hot_p}", "kafka_partition_lag")])
        series[("orders_raw", "kafka_consumer_lag")] = sum(series[(f"orders_raw_p{p}", "kafka_partition_lag")] for p in range(4))
        fresh_bump = np.where(active, 180.0 + t_since * (6.0 * sev_scale), 0.0)
        series[("orders_raw", "freshness_lag_sec")] += fresh_bump
        series[("mart_revenue_daily", "freshness_lag_sec")] += fresh_bump * 0.9
        logs.append({"ts": _iso(onset_dt + timedelta(minutes=2)), "level": "WARN", "component": "orders_raw", "message": f"Hot partition skew on partition={hot_p} (hot key merchant)", "trace": {"partition": hot_p}})
        comp = "orders_raw"
        acceptable = ["orders_raw", f"orders_raw_p{hot_p}"]
        expected_conf = "High"

    elif category == "upstream_data":
        series[("source_api", "row_count")] = np.where(active, np.clip(18.0 + rng.normal(0.0, 4.0, TOTAL_MINUTES), 0.0, 45.0), series[("source_api", "row_count")])
        for c in ("orders_raw", "stg_orders", "fct_orders", "mart_revenue_daily"):
            series[(c, "row_count")] = np.where(active, series[("source_api", "row_count")].copy(), series[(c, "row_count")])
        series[("mart_revenue_daily", "revenue_usd")] = np.where(active, series[("fct_orders", "row_count")] * 48.5, series[("mart_revenue_daily", "revenue_usd")])
        logs.append({"ts": _iso(onset_dt), "level": "ERROR", "component": "source_api", "message": "External partner feed returned 503 Service Unavailable / 0-byte outage", "trace": {"seed": seed}})
        logs.append({"ts": _iso(onset_dt + timedelta(minutes=1)), "level": "INFO", "component": "ingest_orders", "message": "Batch completed cleanly with 0 errors on minimal input", "trace": {"seed": seed}})
        comp = "source_api"
        acceptable = ["source_api"]
        expected_conf = "High"

    elif category == "infra_resource":
        series[("warehouse", "warehouse_cpu_pct")] = np.where(active, np.clip(93.0 + 3.0 * sev_scale + rng.normal(0.0, 1.5, TOTAL_MINUTES), 87.0, 99.8), series[("warehouse", "warehouse_cpu_pct")])
        series[("warehouse", "query_queue_depth")] = np.where(active, np.clip(np.round(24.0 * sev_scale + rng.normal(0.0, 2.5, TOTAL_MINUTES)), 14.0, 45.0), series[("warehouse", "query_queue_depth")])
        mult = np.where(active, 3.2 * max(1.0, sev_scale), 1.0)
        for j in ("ingest_orders", "transform_orders", "build_revenue_mart", "sync_inventory", "refresh_marketing_dims"):
            series[(j, "job_duration_sec")] = series[(j, "job_duration_sec")] * mult
        change_events.append((_iso(onset_dt - timedelta(minutes=2)), "infra", "warehouse", "bi_adhoc_runner", "Ad-hoc analytical storm queued on shared warehouse", "adhoc-storm"))
        logs.append({"ts": _iso(onset_dt + timedelta(minutes=1)), "level": "WARN", "component": "warehouse", "message": "Compute saturation: CPU 95%, ad-hoc queries queued", "trace": {"seed": seed}})
        comp = "warehouse"
        acceptable = ["warehouse"]
        expected_conf = "High"

    else:  # ambiguous
        wave_weak = np.where(active, np.maximum(0.0, np.sin(t_since / 6.0)) * 45.0 + 35.0, 0.0)
        series[("orders_raw", "kafka_consumer_lag")] += wave_weak
        series[("orders_raw_p1", "kafka_partition_lag")] += wave_weak * 0.45
        series[("orders_raw_p2", "kafka_partition_lag")] += wave_weak * 0.55
        series[("orders_raw", "freshness_lag_sec")] += np.where(active, 48.0 + rng.normal(0.0, 6.0, TOTAL_MINUTES), 0.0)
        series[("transform_orders", "job_duration_sec")] += np.where(active, 22.0 + rng.normal(0.0, 4.0, TOTAL_MINUTES), 0.0)
        change_events.append((_iso(onset_dt - timedelta(minutes=6)), "config", "transform_orders", "bob.martinez", "Adjusted micro-batch size 5000 -> 4500", "cfg-custom"))
        logs.append({"ts": _iso(onset_dt + timedelta(minutes=5)), "level": "INFO", "component": "orders_raw", "message": "Minor transient consumer group rebalance; lag oscillating mildly", "trace": {"seed": seed}})
        comp = "orders_raw"
        acceptable = ["orders_raw", "transform_orders", "warehouse", "unknown"]
        expected_conf = "Low"

    gt = {
        "seed": seed,
        "name": f"Custom Seed {seed} ({category})",
        "category": category,
        "component": comp,
        "acceptable_components": acceptable,
        "time": _iso(onset_dt),
        "severity": severity,
        "expected_confidence_label": expected_conf,
    }
    db_path, logs_dir = _write_platform_files(
        output_dir=output_dir,
        timestamps=timestamps,
        ts_strs=ts_strs,
        series=series,
        change_events=change_events,
        schema_history=schema_history,
        extra_logs=logs,
        ground_truth=gt,
    )
    return db_path, logs_dir, gt


def generate_healthy_platform(output_dir: Path, seed: int = 999) -> tuple[Path, Path]:
    """Generate a clean 7-day healthy platform window (negative control)."""
    rng = np.random.default_rng(seed)
    start_time = BASE_END_TIME - timedelta(minutes=TOTAL_MINUTES - 1)
    timestamps = [start_time + timedelta(minutes=i) for i in range(TOTAL_MINUTES)]
    ts_strs = [_iso(dt) for dt in timestamps]
    diurnal = np.array([_diurnal_factor(dt) for dt in timestamps], dtype=np.float64)

    series, change_events, schema_history, logs = _base_healthy_platform(rng, start_time, ts_strs, diurnal)
    return _write_platform_files(
        output_dir=output_dir,
        timestamps=timestamps,
        ts_strs=ts_strs,
        series=series,
        change_events=change_events,
        schema_history=schema_history,
        extra_logs=logs,
        ground_truth=None,
    )
