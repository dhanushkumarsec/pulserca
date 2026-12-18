# Change Approval Package: INC-S4 (Upstream Source Outage)

> **Read-Only Guarantee:** PulseRCA never executes remediation steps. All actions below are advisory proposals awaiting human review and approval.

## 1. Incident Summary
- **Incident ID:** `INC-S4-202612181100`
- **Scenario:** `4 — Upstream Source Outage`
- **Detected / Onset (UTC):** `2026-12-18T08:30:00Z`
- **Affected Lineage Path:** `source_api`
- **Blast Radius:** `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`
- **Summary:** External upstream source_api outage/supply drop reduced ingested row_count to near zero with zero internal job errors or code/schema changes ([E14], [E2], [E20], [E4], [E9]).

## 2. Root Cause & Confidence
- **Category:** `upstream_data`
- **Attributed Component:** `source_api`
- **Root Cause:** External upstream source_api outage/feed stall dropped incoming event volume by >95% with no internal job failures or internal changes ([E9], [E14], [E4], [E2]).
- **Confidence:** **1.00 (High)**
- **Confidence Rubric:** Rubric=1.00 (sources=0.35 [4 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).
- **Cited Evidence IDs:** `E14`, `E2`, `E20`, `E4`, `E9`, `E1`, `E7`

### Supporting & Contextual Evidence
| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E14` | `supports` | `logs:source_api` | Found 5 log entries for component='source_api' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 2 change_events in [2026-12-17T08:30:00Z, 2026-12-18T11:00:00Z]. |
| `E20` | `supports` | `logs:ingest_orders` | Found 7 log entries for component='ingest_orders' (query='', level=ANY). |
| `E4` | `supports` | `job_runs:*` | Found 65 job_runs for job='*' (0 failures) in [2026-12-18T07:45:00Z, 2026-12-18T11:00:00Z]. |
| `E9` | `supports` | `baseline_comparison:source_api.row_count` | source_api.row_count over last 180m: current_mean=200.6038 vs baseline_median=1316.9881 (z=-7.24, -84.7%). |
| `E1` | `context` | `lineage:source_api` | Lineage for source_api (both, depth=7): upstream=[], downstream=['orders_raw', 'orders_raw_p0', 'orders_raw_p1', 'orders_raw_p2', 'orders_raw_p3', 'ingest_orders', 'stg_orders', 'transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.0996 vs baseline_median=33.3762 (z=-0.14, -0.7%). |

## 3. Recommended Remediation Steps (Advisory Only) & Risk / Impact
| Step | Proposed Action | Risk / Operational Impact |
|---|---|---|
| 1 | Escalate to external `source_api` partner team with `HTTP 503` / empty-batch log timestamps. | None (external coordination only; no internal pipeline changes). |
| 2 | Keep internal jobs running with idempotent empty-batch handling (no code rollback required). | Low: Downstream daily mart will show reduced volume until partner feed resumes. |
| 3 | Trigger bounded replay/backfill from `source_api` once external outage resolves. | Medium: Catch-up backlog may temporarily raise `orders_raw` consumer lag and warehouse utilization. |

## 4. Rollback Plan
Pause or rate-limit the replay job if catch-up ingestion saturates `orders_raw` or shared warehouse capacity.

## 5. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approved`  /  `[ ] Rejected` |
| **Approver Name / Handle** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Notes / Conditions** | `______________________________` |
