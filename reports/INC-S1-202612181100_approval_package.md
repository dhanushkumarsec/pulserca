# PulseRCA Approval Package: INC-S1-202612181100

> **Gate State:** `AWAITING_APPROVAL` — PulseRCA is strictly read-only and never executes remediation steps.

## 1. Executive Summary (What / Where / Why)
- **What happened:** Upstream schema drift in source_api broke field 'customer_id' without downstream contract migration ([E2], [E3], [E14]).
- **Where it originated:** `source_api` along `source_api -> orders_raw -> ingest_orders -> stg_orders` (blast radius: `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`)
- **Why it propagated:** At 2026-12-18T07:57:00Z, source_api emitted a breaking schema change for 'customer_id' ([E2], [E3]); stg_orders mapped missing 'customer_id' to NULL ([E10], [E16]), causing downstream mart_revenue_daily revenue to drop ([E12], [E1]).
- **Plain-Language Summary:** Upstream schema drift at source_api renamed 'customer_id', causing null_rate_customer_id to spike in stg_orders and mart_revenue_daily revenue to drop ([E10], [E14], [E16], [E2], [E3]).

## 2. Diagnosis, Confidence Rubric & Evidence
- **Incident ID:** `INC-S1-202612181100`
- **Category:** `schema_drift`
- **Estimated Onset (UTC):** `2026-12-18T07:57:00Z`
- **Confidence:** **1.00 (High)**
- **Confidence Rubric Breakdown:** Rubric=1.00 (sources=0.35 [3 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).

| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E10` | `supports` | `baseline_comparison:stg_orders.null_rate_customer_id` | stg_orders.null_rate_customer_id over last 180m: current_mean=0.972 vs baseline_median=0.004 (z=816.14, +24532.1%). |
| `E14` | `supports` | `logs:source_api` | Found 5 log entries for component='source_api' (query='', level=ANY). |
| `E16` | `supports` | `logs:stg_orders` | Found 5 log entries for component='stg_orders' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:01:00Z, 2026-12-18T11:00:00Z]. |
| `E3` | `supports` | `schema_history:*` | Found 2 schema_history events for table='*' in [2026-12-17T08:01:00Z, 2026-12-18T11:00:00Z]. |
| `E1` | `context` | `lineage:stg_orders` | Lineage for stg_orders (both, depth=7): upstream=['ingest_orders', 'orders_raw', 'warehouse', 'source_api'], downstream=['transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.2451 vs baseline_median=33.3264 (z=-0.04, -0.4%). |

## 3. Hypotheses Ruled Out
- **`code_deploy_config`**: Recent deploy or config change in transform_orders introduced join fan-out or processing regression. — *Reason:* fct_orders.duplicate_rate=0.002 (z=-0.04), max_tx_ratio=1.00, deploys=0, configs=0 (evidence: ['E11', 'E2', 'E4'])
- **`kafka_skew`**: Kafka hot-partition skew or consumer lag on orders_raw delayed ingestion and breached freshness. — *Reason:* top_partition=orders_raw_p1 avg_lag=16.5, skew_ratio=1.1x, max_freshness=40.4s (evidence: ['E13', 'E8'])
- **`upstream_data`**: External upstream source_api outage/supply drop reduced row volume with no internal job errors. — *Reason:* source_api.row_count pct_change=-4.6% (z=-0.43), job_failures=0 (evidence: ['E9'])
- **`infra_resource`**: Shared warehouse compute saturation (CPU/queue depth) slowed jobs across unrelated pipelines. — *Reason:* warehouse_cpu=44.5% (z=-0.22), queue_depth=2.3, sibling_dur_z=-0.04 (evidence: ['E5', 'E6', 'E7'])

## 4. Ranked Remediation Actions (Advisory Only)
### Rank 1: Restore / remap drifted column (null_rate_customer_id) in ingest_orders / stg_orders (`ACT-001` · `restore_or_remap_schema`)
- **Description:** Update stg_orders field extraction to remap the renamed upstream key back onto the expected column (null_rate_customer_id) so customer/order joins succeed (E10, E14, E16, E2, E3).
- **Risk Level:** **Low** — Backward-compatible COALESCE mapping preserves both old and new payloads.
- **Action Confidence:** `0.98` (bounded by diagnosis confidence `1.00`)
- **Suggested Owner / Effort:** `data-ingestion-team` (30-45m)
- **Supporting Evidence:** `E10`, `E14`, `E16`, `E2`, `E3`
- **Impact:** Affected assets: `ingest_orders`, `stg_orders` | Blast radius: `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Restores downstream mart completeness in mart_revenue_daily. | Estimated downtime: None (streaming/batch compatible coalesce)
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **schema_drift_confirmed**: schema_history_events=2, stg_orders.null_rate_customer_id=0.972. (evidence: ['E3', 'E10'])
  - `[PASS]` **raw_topic_retention_available**: 7-day telemetry and orders_raw metrics verified continuously present. (evidence: ['E10'])
- **Validation Approach:** Monitor `stg_orders.null_rate_customer_id` (baseline `0.004`) for `30m` — Verify stg_orders.null_rate_customer_id drops below 0.02 (baseline=0.0040) and mart_revenue_daily recovers to >= 85% of baseline. (verifier: `data-ingestion-team`)
- **Rollback Plan (Max `15m`, Maker: `data-ingestion-team`):** Revert staging SQL mapping commit if coalesce precedence corrupts non-null customer keys.; Restore pre-backfill mart_revenue_daily partition snapshot. | Triggers: stg_orders.null_rate_customer_id worsens by >20% or job_failure >= 1 within 15m of change.

### Rank 2: Backfill stg_orders, fct_orders, and mart_revenue_daily for impacted window (`ACT-002` · `deduplicate_and_backfill_downstream`)
- **Description:** Reprocess events from 2026-12-18T07:57:00Z onward after schema remap is deployed to recover dropped mart_revenue_daily rows (E10, E14, E16, E2, E3).
- **Risk Level:** **Medium** — Temporary warehouse compute spike during 3h partition replay.
- **Action Confidence:** `0.94` (bounded by diagnosis confidence `1.00`)
- **Suggested Owner / Effort:** `data-platform-oncall` (30-60m)
- **Supporting Evidence:** `E10`, `E14`, `E16`, `E2`, `E3`
- **Impact:** Affected assets: `stg_orders`, `fct_orders`, `mart_revenue_daily` | Blast radius: `orders_raw`, `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Eliminates the ~88% revenue reporting drop across impacted hours. | Estimated downtime: None (atomic partition swap)
- **Preconditions (Read-Only Verified):**
  - `[FAIL]` **upstream_source_clean**: stg_orders.null_rate_customer_id=0.972 (baseline=0.004). (evidence: ['E10'])
  - `[UNKNOWN]` **root_cause_fix_ready**: Pending human approval of Rank 1 corrective action. (evidence: ['E2'])
- **Validation Approach:** Monitor `mart_revenue_daily.revenue_usd` (baseline `62800.9693`) for `30m` — Verify mart_revenue_daily.revenue_usd returns within 10% of baseline (62800.9693) and fct_orders.duplicate_rate < 0.01. (verifier: `data-platform-oncall`)
- **Rollback Plan (Max `15m`, Maker: `data-platform-oncall`):** Restore pre-backfill snapshot of fct_orders and mart_revenue_daily partitions. | Triggers: mart_revenue_daily.revenue_usd worsens by >20% or job_failure >= 1 within 15m of change.

## 5. Open Questions / Unknowns
- None identified.

## 6. Audit Summary
- **Investigation Mode:** `Offline` (`offline`)
- **Tool Calls Executed:** `21`
- **Writes Performed:** `0`
- **DB SHA-256 Before:** `ff928d96f98e96a11034b4c5c0a9d0784f0cb9c6a06b388e8387d9c1b33ca710`
- **DB SHA-256 After:** `ff928d96f98e96a11034b4c5c0a9d0784f0cb9c6a06b388e8387d9c1b33ca710` (Unchanged: `True`)

## 7. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approve`  /  `[ ] Reject`  /  `[ ] Request more investigation` |
| **Approver** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Comment** | `______________________________` |
