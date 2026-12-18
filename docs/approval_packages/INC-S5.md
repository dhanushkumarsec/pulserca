# Change Approval Package: INC-S5 (Warehouse Resource Contention)

> **Read-Only Guarantee:** PulseRCA never executes remediation steps. All actions below are advisory proposals awaiting human review and approval.

## 1. Incident Summary
- **Incident ID:** `INC-S5-202612181100`
- **Scenario:** `5 — Warehouse Resource Contention`
- **Detected / Onset (UTC):** `2026-12-18T08:08:00Z`
- **Affected Lineage Path:** `warehouse -> build_revenue_mart -> mart_revenue_daily`
- **Blast Radius:** `build_revenue_mart`, `transform_orders`, `ingest_orders`, `mart_revenue_daily`, `fct_orders`, `stg_orders`
- **Summary:** Shared warehouse resource contention (CPU ~96%, high queue depth) slowed jobs across both orders and unrelated sibling pipelines ([E19], [E2], [E5], [E6], [E7]).

## 2. Root Cause & Confidence
- **Category:** `infra_resource`
- **Attributed Component:** `warehouse`
- **Root Cause:** Ad-hoc query storm saturated shared warehouse compute, spiking CPU and query queue depth and degrading job_duration_sec across unrelated jobs ([E5], [E6], [E7], [E19]).
- **Confidence:** **1.00 (High)**
- **Confidence Rubric:** Rubric=1.00 (sources=0.35 [3 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).
- **Cited Evidence IDs:** `E19`, `E2`, `E5`, `E6`, `E7`, `E1`

### Supporting & Contextual Evidence
| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E19` | `supports` | `logs:warehouse` | Found 5 log entries for component='warehouse' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:10:00Z, 2026-12-18T11:00:00Z]. |
| `E5` | `supports` | `baseline_comparison:warehouse.warehouse_cpu_pct` | warehouse.warehouse_cpu_pct over last 180m: current_mean=92.4856 vs baseline_median=45.0643 (z=13.3, +105.5%). |
| `E6` | `supports` | `baseline_comparison:warehouse.query_queue_depth` | warehouse.query_queue_depth over last 180m: current_mean=26.4862 vs baseline_median=2.0 (z=16.52, +1044.8%). |
| `E7` | `supports` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=114.2682 vs baseline_median=33.3045 (z=39.24, +242.9%). |
| `E1` | `context` | `lineage:mart_revenue_daily` | Lineage for mart_revenue_daily (both, depth=7): upstream=['build_revenue_mart', 'fct_orders', 'warehouse', 'transform_orders', 'stg_orders', 'ingest_orders', 'orders_raw', 'source_api'], downstream=[]. |

## 3. Recommended Remediation Steps (Advisory Only) & Risk / Impact
| Step | Proposed Action | Risk / Operational Impact |
|---|---|---|
| 1 | Throttle or terminate runaway ad-hoc queries from `bi_adhoc_runner` on the shared warehouse. | Medium: Interrupts in-flight ad-hoc BI/backfill reports for `bi_adhoc_runner`. |
| 2 | Isolate ad-hoc BI/backfill workloads onto a dedicated secondary warehouse compute pool. | Low-Medium: Increases cloud compute spend for the isolated pool, while protecting production SLAs. |
| 3 | Configure per-user concurrency and query timeout guardrails on the production warehouse. | Low: Long-running legitimate ad-hoc queries may require explicit queue routing. |

## 4. Rollback Plan
Restore default warehouse concurrency limits and allow `bi_adhoc_runner` re-submission during off-peak hours if critical business reporting was blocked.

## 5. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approved`  /  `[ ] Rejected` |
| **Approver Name / Handle** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Notes / Conditions** | `______________________________` |
