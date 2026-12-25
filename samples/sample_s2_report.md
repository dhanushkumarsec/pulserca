# PulseRCA Incident Report: INC-S2-202612181100

- **Scenario:** 2
- **Category:** `code_deploy_config`
- **Root-Cause Component:** `transform_orders`
- **Estimated Onset:** `2026-12-18T08:11:00Z`
- **Confidence:** **1.00 (High)**
- **Investigation Mode:** `deterministic` (20 read-only tool calls)
- **Generated At:** `2026-12-25T09:44:17Z`

## Executive Summary
Bad deploy of transform_orders v2.4.1 introduced a join fan-out, elevating fct_orders duplicate_rate and inflating mart_revenue_daily revenue ([E11], [E12], [E18], [E2], [E4]).

## Root Cause (What)
Deploy of transform_orders v2.4.1 introduced a many-to-many join fan-out ([E2], [E4]).

## Location & Lineage Path (Where)
- **Component:** `transform_orders`
- **Lineage Path:** `transform_orders -> fct_orders`
- **Blast Radius:** `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`

## Causal Explanation (Why)
At 2026-12-18T08:11:00Z, transform_orders v2.4.1 was deployed ([E2]); rows_out/rows_in expanded to ~1.85x ([E4]), spiking fct_orders duplicate_rate and inflating mart_revenue_daily revenue ([E11], [E18], [E12]).

### Timeline
| Timestamp | Component | Event | Evidence |
|---|---|---|---|
| `2026-12-18T08:11:00Z` | `transform_orders` | Deployed v2.4.1 loyalty join refactor | `E2` |
| `2026-12-18T08:15:00Z` | `transform_orders` | rows_out/rows_in jumped to ~1.85x | `E4` |
| `2026-12-18T11:00:00Z` | `fct_orders` | duplicate_rate surged to ~0.46 | `E11` |

## Detected Signals (Stage A)
| Signal | Component | Metric | Deviation | Baseline | Recent | Method |
|---|---|---|---|---|---|---|
| `SIG-001` | `fct_orders` | `duplicate_rate` | `+166.3σ` | `0.0021` | `0.4581` | `rolling_median_mad_ewma+SLA:duplicate_rate>0.05` |
| `SIG-002` | `fct_orders` | `row_count` | `+34.3σ` | `1356.6647` | `2552.9013` | `rolling_median_mad_ewma` |
| `SIG-004` | `mart_revenue_daily` | `row_count` | `+34.3σ` | `1356.6647` | `2552.9013` | `rolling_median_mad_ewma` |
| `SIG-003` | `mart_revenue_daily` | `revenue_usd` | `+30.5σ` | `65782.1247` | `123560.3908` | `rolling_median_mad_ewma` |

## Evidence Table
| ID | Relation | Source | Finding |
|---|---|---|---|
| `E11` | `supports` | `baseline_comparison:fct_orders.duplicate_rate` | fct_orders.duplicate_rate over last 180m: current_mean=0.4226 vs baseline_median=0.002 (z=472.81, +20651.7%). |
| `E12` | `supports` | `baseline_comparison:mart_revenue_daily.revenue_usd` | mart_revenue_daily.revenue_usd over last 180m: current_mean=107919.4981 vs baseline_median=63324.7252 (z=5.77, +71.0%). |
| `E18` | `supports` | `logs:fct_orders` | Found 5 log entries for component='fct_orders' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:15:00Z, 2026-12-18T11:00:00Z]. |
| `E4` | `supports` | `job_runs:*` | Found 70 job_runs for job='*' (0 failures) in [2026-12-18T07:30:00Z, 2026-12-18T11:00:00Z]. |
| `E1` | `context` | `lineage:fct_orders` | Lineage for fct_orders (both, depth=7): upstream=['transform_orders', 'stg_orders', 'warehouse', 'ingest_orders', 'orders_raw', 'source_api'], downstream=['build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.2673 vs baseline_median=33.2904 (z=-0.01, -0.2%). |

## Ranked Hypotheses
1. **[SUPPORTED]** `code_deploy_config` (`transform_orders`, score=1.00) — Recent deploy or config change in transform_orders introduced join fan-out or processing regression. (for: ['E11', 'E12', 'E18', 'E2', 'E4'], against: [])
2. **[REFUTED]** `upstream_data` (`source_api`, score=0.00) — External upstream source_api outage/supply drop reduced row volume with no internal job errors. (for: [], against: ['E9'])
3. **[REFUTED]** `schema_drift` (`source_api`, score=0.00) — Upstream payload schema drift broke column mapping (e.g., customer_id -> cust_id) in stg_orders. (for: [], against: ['E10', 'E3'])
4. **[REFUTED]** `kafka_skew` (`orders_raw`, score=0.00) — Kafka hot-partition skew or consumer lag on orders_raw delayed ingestion and breached freshness. (for: [], against: ['E13', 'E8'])
5. **[REFUTED]** `infra_resource` (`warehouse`, score=0.00) — Shared warehouse compute saturation (CPU/queue depth) slowed jobs across unrelated pipelines. (for: [], against: ['E5', 'E6', 'E7'])

## Hypotheses Ruled Out
- **`schema_drift`**: Upstream payload schema drift broke column mapping (e.g., customer_id -> cust_id) in stg_orders. — *Reason:* stg_orders.null_rate_customer_id=0.004 (z=0.2), recent_schema_changes=0 (evidence: ['E10', 'E3'])
- **`kafka_skew`**: Kafka hot-partition skew or consumer lag on orders_raw delayed ingestion and breached freshness. — *Reason:* top_partition=orders_raw_p1 avg_lag=16.6, skew_ratio=1.1x, max_freshness=40.0s (evidence: ['E13', 'E8'])
- **`upstream_data`**: External upstream source_api outage/supply drop reduced row volume with no internal job errors. — *Reason:* source_api.row_count pct_change=-4.3% (z=-0.41), job_failures=0 (evidence: ['E9'])
- **`infra_resource`**: Shared warehouse compute saturation (CPU/queue depth) slowed jobs across unrelated pipelines. — *Reason:* warehouse_cpu=44.5% (z=-0.19), queue_depth=2.2, sibling_dur_z=-0.01 (evidence: ['E5', 'E6', 'E7'])

## Confidence Rubric
Rubric=1.00 (sources=0.35 [4 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).

## Unknowns
- None noted.

## Recommended Actions (Advisory Only — Never Executed)
- Roll back transform_orders from v2.4.1 to previous known-good version.
- Add uniqueness/cardinality assertion on order_id in transform_orders CI and runtime checks.
- Re-run transform_orders and build_revenue_mart for the affected window after rollback.
