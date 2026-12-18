# Change Approval Package: INC-S1 (Upstream Schema Drift)

> **Read-Only Guarantee:** PulseRCA never executes remediation steps. All actions below are advisory proposals awaiting human review and approval.

## 1. Incident Summary
- **Incident ID:** `INC-S1-202612181100`
- **Scenario:** `1 — Upstream Schema Drift`
- **Detected / Onset (UTC):** `2026-12-18T07:57:00Z`
- **Affected Lineage Path:** `source_api -> orders_raw -> ingest_orders -> stg_orders`
- **Blast Radius:** `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`
- **Summary:** Upstream schema drift at source_api renamed 'customer_id' to 'cust_id', causing null_rate_customer_id to spike in stg_orders and mart_revenue_daily revenue to drop ([E10], [E14], [E16], [E2], [E3]).

## 2. Root Cause & Confidence
- **Category:** `schema_drift`
- **Attributed Component:** `source_api`
- **Root Cause:** Upstream schema drift in source_api renamed field 'customer_id' -> 'cust_id' without downstream contract migration ([E2], [E3], [E14]).
- **Confidence:** **1.00 (High)**
- **Confidence Rubric:** Rubric=1.00 (sources=0.35 [3 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).
- **Cited Evidence IDs:** `E10`, `E14`, `E16`, `E2`, `E3`, `E1`, `E7`

### Supporting & Contextual Evidence
| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E10` | `supports` | `baseline_comparison:stg_orders.null_rate_customer_id` | stg_orders.null_rate_customer_id over last 180m: current_mean=0.972 vs baseline_median=0.004 (z=816.14, +24532.1%). |
| `E14` | `supports` | `logs:source_api` | Found 5 log entries for component='source_api' (query='', level=ANY). |
| `E16` | `supports` | `logs:stg_orders` | Found 5 log entries for component='stg_orders' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:01:00Z, 2026-12-18T11:00:00Z]. |
| `E3` | `supports` | `schema_history:*` | Found 2 schema_history events for table='*' in [2026-12-17T08:01:00Z, 2026-12-18T11:00:00Z]. |
| `E1` | `context` | `lineage:stg_orders` | Lineage for stg_orders (both, depth=7): upstream=['ingest_orders', 'orders_raw', 'warehouse', 'source_api'], downstream=['transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.2451 vs baseline_median=33.3264 (z=-0.04, -0.4%). |

## 3. Recommended Remediation Steps (Advisory Only) & Risk / Impact
| Step | Proposed Action | Risk / Operational Impact |
|---|---|---|
| 1 | Update `ingest_orders` / `stg_orders` schema mapping to coalesce `cust_id` and `customer_id`. | Low-Medium: Incorrect coalesce precedence could mis-map rows if both keys ever appear simultaneously. |
| 2 | Add schema contract validation gate on `orders_raw` prior to `stg_orders` load. | Low: Strict contract enforcement may quarantine unexpected partner payloads until reviewed. |
| 3 | Backfill affected `stg_orders`, `fct_orders`, and `mart_revenue_daily` partitions from `orders_raw`. | Medium: Reprocessing ~3h of data increases temporary warehouse CPU and write I/O. |

## 4. Rollback Plan
Revert the `stg_orders` mapping SQL/config to the prior version and restore the pre-backfill `mart_revenue_daily` snapshot/partition if coalesce logic produces unexpected customer joins.

## 5. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approved`  /  `[ ] Rejected` |
| **Approver Name / Handle** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Notes / Conditions** | `______________________________` |
