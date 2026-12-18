"""Scenario definitions and ground truth specs for PulseRCA."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any


BASE_END_TIME = datetime(2026, 12, 18, 11, 0, 0, tzinfo=timezone.utc)
DAYS = 7
TOTAL_MINUTES = DAYS * 24 * 60  # 10,080 minutes


LINEAGE_EDGES: list[tuple[str, str]] = [
    ("source_api", "orders_raw"),
    ("orders_raw", "orders_raw_p0"),
    ("orders_raw", "orders_raw_p1"),
    ("orders_raw", "orders_raw_p2"),
    ("orders_raw", "orders_raw_p3"),
    ("orders_raw", "ingest_orders"),
    ("ingest_orders", "stg_orders"),
    ("stg_orders", "transform_orders"),
    ("transform_orders", "fct_orders"),
    ("fct_orders", "build_revenue_mart"),
    ("build_revenue_mart", "mart_revenue_daily"),
    # Sibling unrelated pipeline for scope localization
    ("inventory_api", "inventory_raw"),
    ("inventory_raw", "sync_inventory"),
    ("sync_inventory", "dim_inventory"),
    ("marketing_api", "refresh_marketing_dims"),
    ("refresh_marketing_dims", "dim_campaigns"),
    # Shared compute warehouse affects all transformation/load jobs
    ("warehouse", "ingest_orders"),
    ("warehouse", "transform_orders"),
    ("warehouse", "build_revenue_mart"),
    ("warehouse", "sync_inventory"),
    ("warehouse", "refresh_marketing_dims"),
]


PIPELINE_COMPONENTS = [
    "source_api",
    "orders_raw",
    "orders_raw_p0",
    "orders_raw_p1",
    "orders_raw_p2",
    "orders_raw_p3",
    "ingest_orders",
    "stg_orders",
    "transform_orders",
    "fct_orders",
    "build_revenue_mart",
    "mart_revenue_daily",
    "warehouse",
    "sync_inventory",
    "dim_inventory",
    "refresh_marketing_dims",
]


@dataclass
class ScenarioSpec:
    scenario_id: int
    name: str
    slug: str
    onset_offset_minutes_from_end: int
    category: str
    root_cause_component: str
    acceptable_components: list[str]
    expected_confidence_label: str
    root_cause_description: str
    extra_metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def onset_ts(self) -> datetime:
        return BASE_END_TIME - timedelta(minutes=self.onset_offset_minutes_from_end)


SCENARIOS: dict[int, ScenarioSpec] = {
    1: ScenarioSpec(
        scenario_id=1,
        name="Upstream Schema Drift",
        slug="upstream_schema_drift",
        onset_offset_minutes_from_end=180,  # 08:00Z
        category="schema_drift",
        root_cause_component="source_api",
        acceptable_components=["source_api", "stg_orders", "orders_raw"],
        expected_confidence_label="High",
        root_cause_description=(
            "Upstream source_api renamed payload field 'customer_id' to 'cust_id', "
            "causing null_rate_customer_id in stg_orders to spike to ~99% and "
            "downstream mart_revenue_daily revenue to drop sharply."
        ),
    ),
    2: ScenarioSpec(
        scenario_id=2,
        name="Bad Deploy Join Fan-Out",
        slug="bad_deploy_fanout",
        onset_offset_minutes_from_end=165,  # 08:15Z
        category="code_deploy_config",
        root_cause_component="transform_orders",
        acceptable_components=["transform_orders"],
        expected_confidence_label="High",
        root_cause_description=(
            "Deploy of transform_orders v2.4.1 introduced a many-to-many join fan-out, "
            "causing duplicate_rate in fct_orders to jump to ~0.46 and mart_revenue_daily "
            "revenue_usd to inflate ~1.85x."
        ),
    ),
    3: ScenarioSpec(
        scenario_id=3,
        name="Kafka Partition Skew",
        slug="kafka_partition_skew",
        onset_offset_minutes_from_end=195,  # 07:45Z
        category="kafka_skew",
        root_cause_component="orders_raw",
        acceptable_components=["orders_raw", "orders_raw_p2"],
        expected_confidence_label="High",
        root_cause_description=(
            "Hot-key traffic skew concentrated messages onto Kafka partition 2 (orders_raw_p2), "
            "causing kafka_partition_lag on partition 2 to surge while partitions 0, 1, and 3 "
            "remained near zero, breaching downstream freshness SLAs."
        ),
    ),
    4: ScenarioSpec(
        scenario_id=4,
        name="Upstream Source Outage",
        slug="upstream_source_outage",
        onset_offset_minutes_from_end=150,  # 08:30Z
        category="upstream_data",
        root_cause_component="source_api",
        acceptable_components=["source_api"],
        expected_confidence_label="High",
        root_cause_description=(
            "External upstream source_api suffered an outage/feed stall, dropping ingested "
            "row_count to near zero with zero internal job failures and no internal changes."
        ),
    ),
    5: ScenarioSpec(
        scenario_id=5,
        name="Warehouse Resource Contention",
        slug="warehouse_resource_contention",
        onset_offset_minutes_from_end=170,  # 08:10Z
        category="infra_resource",
        root_cause_component="warehouse",
        acceptable_components=["warehouse"],
        expected_confidence_label="High",
        root_cause_description=(
            "Heavy ad-hoc query storm saturated warehouse compute (warehouse_cpu_pct ~96%, "
            "query_queue_depth > 25), causing job_duration_sec to spike across unrelated jobs."
        ),
    ),
    6: ScenarioSpec(
        scenario_id=6,
        name="Ambiguous Overlapping Signals",
        slug="ambiguous_overlapping",
        onset_offset_minutes_from_end=140,  # 08:40Z
        category="ambiguous",
        root_cause_component="orders_raw",
        acceptable_components=["orders_raw", "transform_orders", "warehouse", "unknown"],
        expected_confidence_label="Low",
        root_cause_description=(
            "Inconclusive incident with two overlapping weak signals (minor config update on "
            "transform_orders and mild fluctuating lag on orders_raw) without sufficient "
            "corroborating evidence to isolate a single root cause."
        ),
    ),
}
