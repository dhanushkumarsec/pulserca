# PulseRCA Approval Package: INC-S3-202612181100

> **Gate State:** `AWAITING_APPROVAL` — PulseRCA is strictly read-only and never executes remediation steps.

## 1. Executive Summary (What / Where / Why)
- **What happened:** Hot-key partition skew on orders_raw_p2 overloaded single-partition consumption while sibling partitions remained near zero ([E8], [E15]).
- **Where it originated:** `orders_raw` along `orders_raw` (blast radius: `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`)
- **Why it propagated:** Starting around 2026-12-18T07:45:00Z, hot-key skew overloaded orders_raw_p2 ([E8], [E15]), driving orders_raw and downstream mart_revenue_daily freshness_lag_sec past the 600s SLA ([E13], [E1]).
- **Plain-Language Summary:** Kafka hot-partition skew concentrated traffic onto orders_raw_p2, growing lag on a single partition and breaching downstream freshness SLA ([E13], [E15], [E8]).

## 2. Diagnosis, Confidence Rubric & Evidence
- **Incident ID:** `INC-S3-202612181100`
- **Category:** `kafka_skew`
- **Estimated Onset (UTC):** `2026-12-18T07:45:00Z`
- **Confidence:** **0.89 (High)**
- **Confidence Rubric Breakdown:** Rubric=0.89 (sources=0.24 [2 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 0.89 (High).

| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E13` | `supports` | `baseline_comparison:orders_raw.freshness_lag_sec` | orders_raw.freshness_lag_sec over last 180m: current_mean=852.9806 vs baseline_median=30.5287 (z=257.5, +2704.3%). |
| `E15` | `supports` | `logs:orders_raw` | Found 5 log entries for component='orders_raw' (query='', level=ANY). |
| `E8` | `supports` | `sqlite:run_select` | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| `E1` | `context` | `lineage:orders_raw` | Lineage for orders_raw (both, depth=7): upstream=['source_api'], downstream=['orders_raw_p0', 'orders_raw_p1', 'orders_raw_p2', 'orders_raw_p3', 'ingest_orders', 'stg_orders', 'transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.0342 vs baseline_median=33.3606 (z=-0.16, -1.0%). |

## 3. Hypotheses Ruled Out
- **`schema_drift`**: Upstream payload schema drift broke column mapping (e.g., customer_id -> cust_id) in stg_orders. — *Reason:* stg_orders.null_rate_customer_id=0.004 (z=0.12), recent_schema_changes=0 (evidence: ['E10', 'E3'])
- **`code_deploy_config`**: Recent deploy or config change in transform_orders introduced join fan-out or processing regression. — *Reason:* fct_orders.duplicate_rate=0.002 (z=-0.04), max_tx_ratio=1.00, deploys=0, configs=0 (evidence: ['E11', 'E2', 'E4'])
- **`upstream_data`**: External upstream source_api outage/supply drop reduced row volume with no internal job errors. — *Reason:* source_api.row_count pct_change=-4.3% (z=-0.39), job_failures=0 (evidence: ['E9'])
- **`infra_resource`**: Shared warehouse compute saturation (CPU/queue depth) slowed jobs across unrelated pipelines. — *Reason:* warehouse_cpu=44.2% (z=-0.29), queue_depth=2.3, sibling_dur_z=-0.16 (evidence: ['E5', 'E6', 'E7'])

## 4. Ranked Remediation Actions (Advisory Only)
### Rank 1: Salt hot merchant_id partition key and scale orders_raw partitions (`ACT-001` · `rebalance_or_repartition_consumers`)
- **Description:** Introduce salted/composite partition keying for hot merchant traffic overloading orders_raw_p2 to drain single-partition backlog and recover freshness SLA (E13, E15, E8).
- **Risk Level:** **Medium** — Partition key salting triggers a brief consumer rebalance and alters per-merchant strict ordering.
- **Action Confidence:** `0.86` (bounded by diagnosis confidence `0.89`)
- **Suggested Owner / Effort:** `streaming-infra-oncall` (30m)
- **Supporting Evidence:** `E13`, `E15`, `E8`
- **Impact:** Affected assets: `orders_raw`, `orders_raw_p2`, `ingest_orders` | Blast radius: `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Restores end-to-end mart_revenue_daily freshness below 600s SLA. | Estimated downtime: 1-3m consumer rebalance
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **partition_skew_confirmed**: Partition avg lags: [{'component': 'orders_raw_p2', 'avg_lag': 23100.91, 'max_lag': 46020.2}, {'component': 'orders_raw_p1', 'avg_lag': 16.53, 'max_lag': 23.13}, {'component': 'orders_raw_p0', 'avg_lag': 15.06, 'max_lag': 22.4}, {'component': 'orders_raw_p3', 'avg_lag': 14.98, 'max_lag': 22.11}] (evidence: ['E8'])
  - `[PASS]` **no_critical_sla_failure**: Observed 0 failed job runs across 20 runs. (evidence: ['E21'])
- **Validation Approach:** Monitor `orders_raw.freshness_lag_sec` (baseline `30.5287`) for `30m` — Verify orders_raw.freshness_lag_sec falls below 200 and freshness_lag_sec < 300s (baseline=30.5). (verifier: `streaming-infra-oncall`)
- **Rollback Plan (Max `15m`, Maker: `streaming-infra-oncall`):** Revert producer partitioner key strategy if salted keys violate downstream ordering invariants.; Retain consumer concurrency override until lag drains. | Triggers: orders_raw.freshness_lag_sec worsens by >20% or job_failure >= 1 within 15m of change.

### Rank 2: Track orders_raw_p2 lag drain rate and downstream freshness SLA recovery (`ACT-002` · `monitor_only`)
- **Description:** Monitor partition lag parity across orders_raw_p0..p3 until freshness_lag_sec drops below SLA (E13, E15, E8).
- **Risk Level:** **Low** — Read-only confirmation step.
- **Action Confidence:** `0.84` (bounded by diagnosis confidence `0.89`)
- **Suggested Owner / Effort:** `oncall-triage` (15-30m observation)
- **Supporting Evidence:** `E13`, `E15`, `E8`
- **Impact:** Affected assets: `orders_raw`, `mart_revenue_daily` | Blast radius: `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Verifies backlog drain without consumer starvation. | Estimated downtime: None
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **no_critical_sla_failure**: Observed 0 failed job runs across 20 runs. (evidence: ['E21'])
- **Validation Approach:** Monitor `orders_raw.freshness_lag_sec` (baseline `30.5287`) for `30m` — Observe orders_raw.freshness_lag_sec over 30m; escalate only if z-score exceeds 4.0 or freshness_lag_sec > 600s (baseline=30.53). (verifier: `streaming-infra-oncall`)
- **Rollback Plan (Max `15m`, Maker: `oncall-triage`):** No system changes performed; escalate immediately to incident commander if anomaly worsens. | Triggers: orders_raw.freshness_lag_sec worsens by >20% or job_failure >= 1 within 15m of change.

## 5. Open Questions / Unknowns
- None identified.

## 6. Audit Summary
- **Investigation Mode:** `Offline` (`offline`)
- **Tool Calls Executed:** `21`
- **Writes Performed:** `0`
- **DB SHA-256 Before:** `65f35875d306754a3412dff0df9a34545487644fbcbab202f9658a00a75f40e0`
- **DB SHA-256 After:** `65f35875d306754a3412dff0df9a34545487644fbcbab202f9658a00a75f40e0` (Unchanged: `True`)

## 7. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approve`  /  `[ ] Reject`  /  `[ ] Request more investigation` |
| **Approver** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Comment** | `______________________________` |
