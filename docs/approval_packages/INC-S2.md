# Change Approval Package: INC-S2 (Bad Deploy Join Fan-Out)

> **Read-Only Guarantee:** PulseRCA never executes remediation steps. All actions below are advisory proposals awaiting human review and approval.

## 1. Incident Summary
- **Incident ID:** `INC-S2-202612181100`
- **Scenario:** `2 — Bad Deploy Join Fan-Out`
- **Detected / Onset (UTC):** `2026-12-18T08:11:00Z`
- **Affected Lineage Path:** `transform_orders -> fct_orders`
- **Blast Radius:** `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`
- **Summary:** Bad deploy of transform_orders v2.4.1 introduced a join fan-out, elevating fct_orders duplicate_rate and inflating mart_revenue_daily revenue ([E11], [E12], [E18], [E2], [E4]).

## 2. Root Cause & Confidence
- **Category:** `code_deploy_config`
- **Attributed Component:** `transform_orders`
- **Root Cause:** Deploy of transform_orders v2.4.1 introduced a many-to-many join fan-out ([E2], [E4]).
- **Confidence:** **1.00 (High)**
- **Confidence Rubric:** Rubric=1.00 (sources=0.35 [4 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).
- **Cited Evidence IDs:** `E11`, `E12`, `E18`, `E2`, `E4`, `E1`, `E7`

### Supporting & Contextual Evidence
| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E11` | `supports` | `baseline_comparison:fct_orders.duplicate_rate` | fct_orders.duplicate_rate over last 180m: current_mean=0.4226 vs baseline_median=0.002 (z=472.81, +20651.7%). |
| `E12` | `supports` | `baseline_comparison:mart_revenue_daily.revenue_usd` | mart_revenue_daily.revenue_usd over last 180m: current_mean=107919.4981 vs baseline_median=63324.7252 (z=5.77, +71.0%). |
| `E18` | `supports` | `logs:fct_orders` | Found 5 log entries for component='fct_orders' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:15:00Z, 2026-12-18T11:00:00Z]. |
| `E4` | `supports` | `job_runs:*` | Found 70 job_runs for job='*' (0 failures) in [2026-12-18T07:30:00Z, 2026-12-18T11:00:00Z]. |
| `E1` | `context` | `lineage:fct_orders` | Lineage for fct_orders (both, depth=7): upstream=['transform_orders', 'stg_orders', 'warehouse', 'ingest_orders', 'orders_raw', 'source_api'], downstream=['build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.2673 vs baseline_median=33.2904 (z=-0.01, -0.2%). |

## 3. Recommended Remediation Steps (Advisory Only) & Risk / Impact
| Step | Proposed Action | Risk / Operational Impact |
|---|---|---|
| 1 | Roll back `transform_orders` from `v2.4.1` to the previous known-good release (`v2.4.0`). | Low: Reverts the loyalty tier lookup refactor; temporarily disables any new feature in `v2.4.1`. |
| 2 | Add `order_id` uniqueness / cardinality fan-out assertion (`rows_out / rows_in <= 1.05`) in `transform_orders`. | Low: Fails future runs early if a join introduces duplicate keys. |
| 3 | Re-run `transform_orders` and `build_revenue_mart` over the impacted window (`08:11Z` onward) to remove duplicates. | Medium: Overwrites inflated `fct_orders` and `mart_revenue_daily` partitions; downstream BI dashboards will reflect corrected lower revenue. |

## 4. Rollback Plan
If rollback to `v2.4.0` causes unexpected downstream schema mismatch, re-deploy `v2.4.1` with a `DISTINCT` / `QUALIFY ROW_NUMBER()` deduplication hotfix on `order_id`.

## 5. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approved`  /  `[ ] Rejected` |
| **Approver Name / Handle** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Notes / Conditions** | `______________________________` |
