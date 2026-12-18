# Change Approval Package: INC-S3 (Kafka Partition Skew)

> **Read-Only Guarantee:** PulseRCA never executes remediation steps. All actions below are advisory proposals awaiting human review and approval.

## 1. Incident Summary
- **Incident ID:** `INC-S3-202612181100`
- **Scenario:** `3 — Kafka Partition Skew`
- **Detected / Onset (UTC):** `2026-12-18T07:45:00Z`
- **Affected Lineage Path:** `orders_raw`
- **Blast Radius:** `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`
- **Summary:** Kafka hot-partition skew concentrated traffic onto orders_raw_p2, growing lag on a single partition and breaching downstream freshness SLA ([E13], [E15], [E8]).

## 2. Root Cause & Confidence
- **Category:** `kafka_skew`
- **Attributed Component:** `orders_raw`
- **Root Cause:** Hot-key partition skew on orders_raw partition 2 (orders_raw_p2) overloaded single-partition consumption while partitions 0, 1, and 3 remained near zero ([E8], [E15]).
- **Confidence:** **0.89 (High)**
- **Confidence Rubric:** Rubric=0.89 (sources=0.24 [2 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 0.89 (High).
- **Cited Evidence IDs:** `E13`, `E15`, `E8`, `E1`, `E7`

### Supporting & Contextual Evidence
| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E13` | `supports` | `baseline_comparison:orders_raw.freshness_lag_sec` | orders_raw.freshness_lag_sec over last 180m: current_mean=852.9806 vs baseline_median=30.5287 (z=257.5, +2704.3%). |
| `E15` | `supports` | `logs:orders_raw` | Found 5 log entries for component='orders_raw' (query='', level=ANY). |
| `E8` | `supports` | `sqlite:run_select` | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| `E1` | `context` | `lineage:orders_raw` | Lineage for orders_raw (both, depth=7): upstream=['source_api'], downstream=['orders_raw_p0', 'orders_raw_p1', 'orders_raw_p2', 'orders_raw_p3', 'ingest_orders', 'stg_orders', 'transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.0342 vs baseline_median=33.3606 (z=-0.16, -1.0%). |

## 3. Recommended Remediation Steps (Advisory Only) & Risk / Impact
| Step | Proposed Action | Risk / Operational Impact |
|---|---|---|
| 1 | Inspect Kafka producer partitioning key for `merch_9918` and introduce composite/salted partition keys. | Medium: Changing partition keys alters per-merchant message ordering guarantees across partitions. |
| 2 | Scale `orders_raw` partition count (e.g., 4 -> 12 partitions) or route high-volume merchant traffic to a dedicated topic. | Medium: Topic repartitioning triggers a brief consumer group rebalance. |
| 3 | Monitor `orders_raw_p2` lag and `mart_revenue_daily` freshness until SLA (`< 600s`) recovers. | None (read-only observation). |

## 4. Rollback Plan
Revert producer partitioner configuration to the previous key strategy if salting breaks downstream stateful ordering assumptions, and retain temporary dedicated consumer scaling.

## 5. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approved`  /  `[ ] Rejected` |
| **Approver Name / Handle** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Notes / Conditions** | `______________________________` |
