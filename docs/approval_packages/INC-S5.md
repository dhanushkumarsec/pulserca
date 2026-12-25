# PulseRCA Approval Package: INC-S5-202612181100

> **Gate State:** `AWAITING_APPROVAL` — PulseRCA is strictly read-only and never executes remediation steps.

## 1. Executive Summary (What / Where / Why)
- **What happened:** Ad-hoc query storm saturated shared warehouse compute, spiking CPU and query queue depth and degrading job_duration_sec across unrelated jobs ([E5], [E6], [E7], [E19]).
- **Where it originated:** `warehouse` along `warehouse -> build_revenue_mart -> mart_revenue_daily` (blast radius: `build_revenue_mart`, `transform_orders`, `ingest_orders`, `mart_revenue_daily`, `fct_orders`, `stg_orders`)
- **Why it propagated:** At 2026-12-18T08:08:00Z, heavy ad-hoc queries queued on the shared warehouse ([E2], [E19]), driving CPU to ~96% and queue depth >25 ([E5], [E6]), slowing orders jobs and unrelated sibling sync_inventory alike ([E7], [E4]).
- **Plain-Language Summary:** Shared warehouse resource contention (CPU ~96%, high queue depth) slowed jobs across both orders and unrelated sibling pipelines ([E19], [E2], [E5], [E6], [E7]).

## 2. Diagnosis, Confidence Rubric & Evidence
- **Incident ID:** `INC-S5-202612181100`
- **Category:** `infra_resource`
- **Estimated Onset (UTC):** `2026-12-18T08:08:00Z`
- **Confidence:** **1.00 (High)**
- **Confidence Rubric Breakdown:** Rubric=1.00 (sources=0.35 [3 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).

| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E19` | `supports` | `logs:warehouse` | Found 5 log entries for component='warehouse' (query='', level=ANY). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:10:00Z, 2026-12-18T11:00:00Z]. |
| `E5` | `supports` | `baseline_comparison:warehouse.warehouse_cpu_pct` | warehouse.warehouse_cpu_pct over last 180m: current_mean=92.4856 vs baseline_median=45.0643 (z=13.3, +105.5%). |
| `E6` | `supports` | `baseline_comparison:warehouse.query_queue_depth` | warehouse.query_queue_depth over last 180m: current_mean=26.4862 vs baseline_median=2.0 (z=16.52, +1044.8%). |
| `E7` | `supports` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=114.2682 vs baseline_median=33.3045 (z=39.24, +242.9%). |
| `E1` | `context` | `lineage:mart_revenue_daily` | Lineage for mart_revenue_daily (both, depth=7): upstream=['build_revenue_mart', 'fct_orders', 'warehouse', 'transform_orders', 'stg_orders', 'ingest_orders', 'orders_raw', 'source_api'], downstream=[]. |

## 3. Hypotheses Ruled Out
- **`schema_drift`**: Upstream payload schema drift broke column mapping (e.g., customer_id -> cust_id) in stg_orders. — *Reason:* stg_orders.null_rate_customer_id=0.004 (z=-0.01), recent_schema_changes=0 (evidence: ['E10', 'E3'])
- **`code_deploy_config`**: Recent deploy or config change in transform_orders introduced join fan-out or processing regression. — *Reason:* fct_orders.duplicate_rate=0.002 (z=0.07), max_tx_ratio=0.99, deploys=0, configs=0 (evidence: ['E11', 'E2', 'E4'])
- **`kafka_skew`**: Kafka hot-partition skew or consumer lag on orders_raw delayed ingestion and breached freshness. — *Reason:* top_partition=orders_raw_p1 avg_lag=16.7, skew_ratio=1.1x, max_freshness=39.2s (evidence: ['E13', 'E8'])
- **`upstream_data`**: External upstream source_api outage/supply drop reduced row volume with no internal job errors. — *Reason:* source_api.row_count pct_change=-3.9% (z=-0.37), job_failures=0 (evidence: ['E9'])

## 4. Ranked Remediation Actions (Advisory Only)
### Rank 1: Throttle ad-hoc BI storm (bi_adhoc_runner) & isolate to dedicated compute pool (`ACT-001` · `scale_or_throttle_warehouse_resources`)
- **Description:** Apply concurrency/queue guardrails to bi_adhoc_runner queries saturating shared warehouse CPU (~96%) and slowing both orders and sync_inventory jobs (E19, E2, E5, E6, E7).
- **Risk Level:** **Medium** — Terminating/throttling ad-hoc queries interrupts in-flight analytical backfill.
- **Action Confidence:** `0.98` (bounded by diagnosis confidence `1.00`)
- **Suggested Owner / Effort:** `analytics-infra-oncall` (15m)
- **Supporting Evidence:** `E19`, `E2`, `E5`, `E6`, `E7`
- **Impact:** Affected assets: `warehouse`, `ingest_orders`, `transform_orders`, `build_revenue_mart`, `sync_inventory` | Blast radius: `build_revenue_mart`, `transform_orders`, `ingest_orders`, `mart_revenue_daily`, `fct_orders`, `stg_orders` | Business effect: Immediately restores ETL slot availability across all pipelines. | Estimated downtime: None (workload isolation)
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **warehouse_saturation_confirmed**: warehouse_cpu_pct current_mean=92.5%. (evidence: ['E5'])
  - `[PASS]` **cross_pipeline_impact_confirmed**: sync_inventory.job_duration_sec z=39.24. (evidence: ['E7'])
- **Validation Approach:** Monitor `warehouse.warehouse_cpu_pct` (baseline `45.0643`) for `30m` — Verify warehouse_cpu_pct < 75% (baseline=45.1%), query_queue_depth <= 5, and job_duration_sec returns to baseline. (verifier: `analytics-infra-oncall`)
- **Rollback Plan (Max `15m`, Maker: `analytics-infra-oncall`):** Restore default concurrency pool limits if legitimate scheduled ETL queries are throttled.; Re-queue paused ad-hoc backfill jobs into an off-peak maintenance window. | Triggers: warehouse.warehouse_cpu_pct worsens by >20% or job_failure >= 1 within 15m of change.

### Rank 2: Verify sibling job_duration_sec recovery across orders & sync_inventory (`ACT-002` · `monitor_only`)
- **Description:** Confirm query_queue_depth returns <= 5 and job_duration_sec normalizes across unrelated jobs (E19, E2, E5, E6, E7).
- **Risk Level:** **Low** — Read-only verification of contention relief.
- **Action Confidence:** `0.96` (bounded by diagnosis confidence `1.00`)
- **Suggested Owner / Effort:** `oncall-triage` (15-30m observation)
- **Supporting Evidence:** `E19`, `E2`, `E5`, `E6`, `E7`
- **Impact:** Affected assets: `warehouse`, `sync_inventory`, `transform_orders` | Blast radius: `build_revenue_mart`, `transform_orders`, `ingest_orders`, `mart_revenue_daily`, `fct_orders`, `stg_orders` | Business effect: Confirms shared compute contention is fully resolved. | Estimated downtime: None
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **no_critical_sla_failure**: Observed 0 failed job runs across 20 runs. (evidence: ['E21'])
- **Validation Approach:** Monitor `warehouse.warehouse_cpu_pct` (baseline `45.0643`) for `30m` — Observe warehouse.warehouse_cpu_pct over 30m; escalate only if z-score exceeds 4.0 or freshness_lag_sec > 600s (baseline=45.06). (verifier: `analytics-infra-oncall`)
- **Rollback Plan (Max `15m`, Maker: `oncall-triage`):** No system changes performed; escalate immediately to incident commander if anomaly worsens. | Triggers: warehouse.warehouse_cpu_pct worsens by >20% or job_failure >= 1 within 15m of change.

## 5. Open Questions / Unknowns
- None identified.

## 6. Audit Summary
- **Investigation Mode:** `Offline` (`offline`)
- **Tool Calls Executed:** `21`
- **Writes Performed:** `0`
- **DB SHA-256 Before:** `c23765b2935a6cc4237d058dabf0a99e63aea35685d285bac12610e065aee222`
- **DB SHA-256 After:** `c23765b2935a6cc4237d058dabf0a99e63aea35685d285bac12610e065aee222` (Unchanged: `True`)

## 7. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approve`  /  `[ ] Reject`  /  `[ ] Request more investigation` |
| **Approver** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Comment** | `______________________________` |
