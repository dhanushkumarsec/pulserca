# PulseRCA Approval Package: INC-S6-202612181100

> **Gate State:** `AWAITING_APPROVAL` — PulseRCA is strictly read-only and never executes remediation steps.

## 1. Executive Summary (What / Where / Why)
- **What happened:** Ambiguous: competing unrefuted hypotheses remain open — minor config change on transform_orders and mild oscillating consumer lag on orders_raw ([E13], [E15], [E2], [E8]).
- **Where it originated:** `orders_raw` along `orders_raw -> ingest_orders -> stg_orders -> transform_orders` (blast radius: `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`)
- **Why it propagated:** Around 2026-12-18T08:41:00Z, overlapping weak signals appeared without strong multi-modal confirmation or SLA failure ([E13], [E15], [E2], [E8]); additional telemetry is needed.
- **Plain-Language Summary:** Inconclusive incident with overlapping weak signals across orders_raw and transform_orders; evidence is insufficient to confirm a single root cause ([E13], [E15], [E2], [E8]).

## 2. Diagnosis, Confidence Rubric & Evidence
- **Incident ID:** `INC-S6-202612181100`
- **Category:** `ambiguous`
- **Estimated Onset (UTC):** `2026-12-18T08:41:00Z`
- **Confidence:** **0.32 (Low)**
- **Confidence Rubric Breakdown:** Rubric=0.32 (sources=0.35 [3 modalities], temporal=0.05, refuted=0.15 [3/4], mechanism=0.05; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.28) -> 0.32 (Low).

| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E13` | `supports` | `baseline_comparison:orders_raw.freshness_lag_sec` | orders_raw.freshness_lag_sec over last 180m: current_mean=70.2948 vs baseline_median=30.4959 (z=12.91, +129.8%). |
| `E15` | `supports` | `logs:orders_raw` | Found 3 log entries for component='orders_raw' (query='', level=ANY). |
| `E8` | `supports` | `sqlite:run_select` | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:41:00Z, 2026-12-18T11:00:00Z]. |
| `E1` | `context` | `lineage:transform_orders` | Lineage for transform_orders (both, depth=7): upstream=['stg_orders', 'warehouse', 'ingest_orders', 'orders_raw', 'source_api'], downstream=['fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.063 vs baseline_median=33.3876 (z=-0.16, -1.0%). |

## 3. Hypotheses Ruled Out
- **`schema_drift`**: Upstream payload schema drift broke column mapping (e.g., customer_id -> cust_id) in stg_orders. — *Reason:* stg_orders.null_rate_customer_id=0.004 (z=-0.19), recent_schema_changes=0 (evidence: ['E10', 'E3'])
- **`upstream_data`**: External upstream source_api outage/supply drop reduced row volume with no internal job errors. — *Reason:* source_api.row_count pct_change=-4.2% (z=-0.4), job_failures=0 (evidence: ['E9'])
- **`infra_resource`**: Shared warehouse compute saturation (CPU/queue depth) slowed jobs across unrelated pipelines. — *Reason:* warehouse_cpu=58.4% (z=3.85), queue_depth=2.2, sibling_dur_z=-0.16 (evidence: ['E5', 'E6', 'E7'])

## 4. Ranked Remediation Actions (Advisory Only)
> **No Corrective Action Proposed:** Diagnosis confidence is 0.32 (Low) with competing unrefuted hypotheses (E13, E15, E8, E2). No corrective mutation is proposed to avoid destabilizing a healthy pipeline component based on inconclusive evidence.

### Rank 1: Collect broker rebalance & micro-batch telemetry before taking action (`ACT-001` · `gather_more_evidence`)
- **Description:** Inspect Kafka broker consumer rebalance logs for orders_raw and worker memory telemetry for transform_orders cfg-882 to disambiguate the overlapping weak signals (E13, E15, E8, E2).
- **Risk Level:** **Low** — Strictly read-only diagnostic collection; zero impact on pipeline execution.
- **Action Confidence:** `0.32` (bounded by diagnosis confidence `0.32`)
- **Suggested Owner / Effort:** `oncall-triage` (20m read-only triage)
- **Supporting Evidence:** `E13`, `E15`, `E2`, `E8`
- **Impact:** Affected assets: `orders_raw`, `transform_orders` | Blast radius: `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Resolves ambiguity without risking unnecessary config rollback. | Estimated downtime: None (read-only diagnostics)
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **competing_hypotheses_open**: Diagnosis confidence=0.32 (Low). (evidence: ['E13', 'E15'])
- **Validation Approach:** Monitor `transform_orders.job_duration_sec` (baseline `77.7387`) for `30m` — Obtain decisive disconfirming evidence to raise confidence >= 0.75 before proposing corrective changes. (verifier: `oncall-triage`)
- **Rollback Plan (Max `15m`, Maker: `oncall-triage`):** No system changes performed; read-only investigation step. | Triggers: transform_orders.job_duration_sec worsens by >20% or job_failure >= 1 within 15m of change.

### Rank 2: Observe orders_raw lag and transform_orders latency for 30 minutes (`ACT-002` · `monitor_only`)
- **Description:** Continue passive monitoring of transform_orders.job_duration_sec and mart_revenue_daily freshness before proposing any config change (E13, E15, E8, E2).
- **Risk Level:** **Low** — Passive observation avoids unnecessary churn while signals remain below critical SLA.
- **Action Confidence:** `0.32` (bounded by diagnosis confidence `0.32`)
- **Suggested Owner / Effort:** `oncall-triage` (15-30m observation)
- **Supporting Evidence:** `E13`, `E15`, `E2`, `E8`
- **Impact:** Affected assets: `orders_raw`, `transform_orders` | Blast radius: `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily` | Business effect: Maintains current SLA visibility without operational disruption. | Estimated downtime: None
- **Preconditions (Read-Only Verified):**
  - `[PASS]` **no_critical_sla_failure**: Observed 0 failed job runs across 20 runs. (evidence: ['E21'])
- **Validation Approach:** Monitor `transform_orders.job_duration_sec` (baseline `77.7387`) for `30m` — Observe transform_orders.job_duration_sec over 30m; escalate only if z-score exceeds 4.0 or freshness_lag_sec > 600s (baseline=77.74). (verifier: `oncall-triage`)
- **Rollback Plan (Max `15m`, Maker: `oncall-triage`):** No system changes performed; escalate immediately to incident commander if anomaly worsens. | Triggers: transform_orders.job_duration_sec worsens by >20% or job_failure >= 1 within 15m of change.

## 5. Open Questions / Unknowns
- Whether config cfg-882 on transform_orders caused latency variance or coincided with Kafka consumer rebalance.
- Partition-level consumer offset commit timings at sub-minute granularity.

## 6. Audit Summary
- **Investigation Mode:** `Offline` (`offline`)
- **Tool Calls Executed:** `21`
- **Writes Performed:** `0`
- **DB SHA-256 Before:** `623b36069087a92ce6c17c7fa533d4af8b403b0f99f8733c030ac74c43c14358`
- **DB SHA-256 After:** `623b36069087a92ce6c17c7fa533d4af8b403b0f99f8733c030ac74c43c14358` (Unchanged: `True`)

## 7. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approve`  /  `[ ] Reject`  /  `[ ] Request more investigation` |
| **Approver** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Comment** | `______________________________` |
