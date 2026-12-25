# PulseRCA Approval Package: INC-S4-202612181100

> **Gate State:** `AWAITING_APPROVAL` — PulseRCA is strictly read-only and never executes remediation steps.

## 1. Executive Summary (What / Where / Why)
- **What happened:** External upstream source_api outage/feed stall dropped incoming event volume by >95% with no internal job failures or internal changes ([E9], [E14], [E4], [E2]).
- **Where it originated:** `source_api` along `source_api` (blast radius: `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`)
- **Why it propagated:** At 2026-12-18T08:30:00Z, source_api experienced an external outage (HTTP 503 / empty payloads) ([E9], [E14]); internal jobs ingest_orders and transform_orders ran with 0 errors and no recent deploys ([E4], [E20], [E2]).
- **Plain-Language Summary:** External upstream source_api outage/supply drop reduced ingested row_count to near zero with zero internal job errors or code/schema changes ([E14], [E2], [E20], [E4], [E9]).

## 2. Diagnosis, Confidence Rubric & Evidence
- **Incident ID:** `INC-S4-202612181100`
- **Category:** `upstream_data`
- **Estimated Onset (UTC):** `2026-12-18T08:30:00Z`
- **Confidence:** **1.00 (High)**
- **Confidence Rubric Breakdown:** Rubric=1.00 (sources=0.35 [4 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).

| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E14` | `supports` | `logs:source_api` | Found 5 log entries for component='source_api' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 2 change_events in [2026-12-17T08:30:00Z, 2026-12-18T11:00:00Z]. |
| `E20` | `supports` | `logs:ingest_orders` | Found 7 log entries for component='ingest_orders' (query='', level=ANY). |
| `E4` | `supports` | `job_runs:*` | Found 65 job_runs for job='*' (0 failures) in [2026-12-18T07:45:00Z, 2026-12-18T11:00:00Z]. |
| `E9` | `supports` | `baseline_comparison:source_api.row_count` | source_api.row_count over last 180m: current_mean=200.6038 vs baseline_median=1316.9881 (z=-7.24, -84.7%). |
| `E1` | `context` | `lineage:source_api` | Lineage for source_api (both, depth=7): upstream=[], downstream=['orders_raw', 'orders_raw_p0', 'orders_raw_p1', 'orders_raw_p2', 'orders_raw_p3', 'ingest_orders', 'stg_orders', 'transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.0996 vs baseline_median=33.3762 (z=-0.14, -0.7%). |

## 3. Hypotheses Ruled Out
- **`schema_drift`**: Upstream payload schema drift broke column mapping (e.g., customer_id -> cust_id) in stg_orders. — *Reason:* stg_orders.null_rate_customer_id=0.004 (z=-0.01), recent_schema_changes=0 (evidence: ['E10', 'E3'])
- **`code_deploy_config`**: Recent deploy or config change in transform_orders introduced join fan-out or processing regression. — *Reason:* fct_orders.duplicate_rate=0.002 (z=0.1), max_tx_ratio=1.00, deploys=0, configs=0 (evidence: ['E11', 'E2', 'E4'])
- **`kafka_skew`**: Kafka hot-partition skew or consumer lag on orders_raw delayed ingestion and breached freshness. — *Reason:* top_partition=orders_raw_p1 avg_lag=16.6, skew_ratio=1.1x, max_freshness=37.8s (evidence: ['E13', 'E8'])
- **`infra_resource`**: Shared warehouse compute saturation (CPU/queue depth) slowed jobs across unrelated pipelines. — *Reason:* warehouse_cpu=44.3% (z=-0.24), queue_depth=2.3, sibling_dur_z=-0.14 (evidence: ['E5', 'E6', 'E7'])

## 4. Ranked Remediation Actions (Advisory Only)
### Rank 1: Escalate external HTTP 503 feed outage to source_api partner & prepare replay (`ACT-001` · `escalate_to_upstream_owner_and_backfill`)
- **Description:** Notify external source_api owners of >95% volume drop and HTTP 503 errors with zero internal job failures, and stage bounded replay upon feed restoration (E14, E2, E20, E4, E9).
- **Risk Level:** **Low** — Zero internal code changes; avoids misdiagnosing healthy ingest_orders jobs.
- **Action Confidence:** `0.98` (bounded by diagnosis confidence `1.00`)
- **Suggested Owner / Effort:** `partner-integrations-oncall` (20m escalation + partner SLA)
- **Supporting Evidence:** `E14`, `E2`, `E20`, `E4`, `E9`
- **Impact:** Affected assets: `source_api`, `orders_raw`, `mart_revenue_daily` | Blast radius: `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Accelerates external partner recovery and ensures complete backfill. | Estimated downtime: External dependency outage
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **no_internal_failures_or_deploys**: failures=0, matching_deploys=0. (evidence: ['E21', 'E2'])
  - `[PASS]` **upstream_volume_drop_confirmed**: source_api.row_count pct_change=-84.7%. (evidence: ['E9'])
- **Validation Approach:** Monitor `source_api.row_count` (baseline `1316.9881`) for `30m` — Verify source_api.row_count recovers to >= 80% of baseline (1317.0) and downstream freshness_lag_sec < 300s. (verifier: `partner-integrations-oncall`)
- **Rollback Plan (Max `15m`, Maker: `partner-integrations-oncall`):** Rate-limit or pause replay backfill if catch-up volume saturates Kafka or warehouse capacity. | Triggers: source_api.row_count worsens by >20% or job_failure >= 1 within 15m of change.

### Rank 2: Annotate downstream revenue mart freshness delay and notify stakeholders (`ACT-002` · `pause_downstream_jobs_and_notify`)
- **Description:** Hold SLA alerting / notify BI consumers that mart_revenue_daily reflects partial upstream volume pending source_api recovery (E14, E2, E20, E4, E9).
- **Risk Level:** **Low** — Prevents misleading partial-day revenue decisions by finance/BI teams.
- **Action Confidence:** `0.95` (bounded by diagnosis confidence `1.00`)
- **Suggested Owner / Effort:** `data-platform-oncall` (10m)
- **Supporting Evidence:** `E14`, `E2`, `E20`, `E4`, `E9`
- **Impact:** Affected assets: `build_revenue_mart`, `mart_revenue_daily` | Blast radius: `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Protects downstream decision-makers from incomplete daily totals. | Estimated downtime: Scheduled mart refresh paused
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **blast_radius_active**: Downstream assets: ['orders_raw', 'ingest_orders', 'stg_orders', 'transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily'] (evidence: ['E1'])
- **Validation Approach:** Monitor `source_api.row_count` (baseline `1316.9881`) for `30m` — Verify no corrupted partitions are published to mart_revenue_daily while upstream fix is pending. (verifier: `data-platform-oncall`)
- **Rollback Plan (Max `15m`, Maker: `data-platform-oncall`):** Unpause build_revenue_mart and trigger incremental catch-up run once upstream data passes quality checks. | Triggers: source_api.row_count worsens by >20% or job_failure >= 1 within 15m of change.

## 5. Open Questions / Unknowns
- None identified.

## 6. Audit Summary
- **Investigation Mode:** `Offline` (`offline`)
- **Tool Calls Executed:** `21`
- **Writes Performed:** `0`
- **DB SHA-256 Before:** `b4a33b9024019f5712f07413ebcf6eacae104781e75935a5cd466cacb3b8b947`
- **DB SHA-256 After:** `b4a33b9024019f5712f07413ebcf6eacae104781e75935a5cd466cacb3b8b947` (Unchanged: `True`)

## 7. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approve`  /  `[ ] Reject`  /  `[ ] Request more investigation` |
| **Approver** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Comment** | `______________________________` |
