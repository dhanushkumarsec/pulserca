# Change Approval Package: INC-S6 (Ambiguous Overlapping Signals)

> **Read-Only Guarantee:** PulseRCA never executes remediation steps. All actions below are advisory proposals awaiting human review and approval.

## 1. Incident Summary
- **Incident ID:** `INC-S6-202612181100`
- **Scenario:** `6 — Ambiguous Overlapping Signals`
- **Detected / Onset (UTC):** `2026-12-18T08:41:00Z`
- **Affected Lineage Path:** `orders_raw -> ingest_orders -> stg_orders -> transform_orders`
- **Blast Radius:** `ingest_orders`, `stg_orders`, `transform_orders`, `fct_orders`, `build_revenue_mart`, `mart_revenue_daily`
- **Summary:** Inconclusive incident with overlapping weak signals across orders_raw and transform_orders; evidence is insufficient to confirm a single root cause ([E13], [E15], [E2], [E8]).

## 2. Root Cause & Confidence
- **Category:** `ambiguous`
- **Attributed Component:** `orders_raw`
- **Root Cause:** Ambiguous: competing unrefuted hypotheses remain open — minor config change on transform_orders and mild oscillating consumer lag on orders_raw ([E13], [E15], [E2], [E8]).
- **Confidence:** **0.32 (Low)**
- **Confidence Rubric:** Rubric=0.32 (sources=0.35 [3 modalities], temporal=0.05, refuted=0.15 [3/4], mechanism=0.05; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.28) -> 0.32 (Low).
- **Cited Evidence IDs:** `E13`, `E15`, `E8`, `E2`, `E1`, `E7`

### Supporting & Contextual Evidence
| Evidence ID | Relation | Source | Finding |
|---|---|---|---|
| `E13` | `supports` | `baseline_comparison:orders_raw.freshness_lag_sec` | orders_raw.freshness_lag_sec over last 180m: current_mean=70.2948 vs baseline_median=30.4959 (z=12.91, +129.8%). |
| `E15` | `supports` | `logs:orders_raw` | Found 3 log entries for component='orders_raw' (query='', level=ANY). |
| `E8` | `supports` | `sqlite:run_select` | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| `E2` | `supports` | `change_events:all` | Found 3 change_events in [2026-12-17T08:41:00Z, 2026-12-18T11:00:00Z]. |
| `E1` | `context` | `lineage:transform_orders` | Lineage for transform_orders (both, depth=7): upstream=['stg_orders', 'warehouse', 'ingest_orders', 'orders_raw', 'source_api'], downstream=['fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| `E7` | `context` | `baseline_comparison:sync_inventory.job_duration_sec` | sync_inventory.job_duration_sec over last 180m: current_mean=33.063 vs baseline_median=33.3876 (z=-0.16, -1.0%). |

## 3. Recommended Remediation Steps (Advisory Only) & Risk / Impact
| Step | Proposed Action | Risk / Operational Impact |
|---|---|---|
| 1 | Do NOT execute automated rollback; observe `orders_raw` consumer lag and `transform_orders` latency for 30 minutes. | Low: Delays action while telemetry stabilizes, avoiding unnecessary churn on an inconclusive signal. |
| 2 | Inspect Kafka broker consumer rebalance logs and `cfg-882` memory metrics (read-only) to disambiguate hypotheses. | None (read-only diagnostics). |
| 3 | Only if latency continues climbing, revert `transform_orders` config `cfg-882` (`batch_size=4500 -> 5000`) as a controlled test. | Low: Reverts micro-batch memory tuning; requires another 15-minute observation window. |

## 4. Rollback Plan
Re-apply `cfg-882` (`batch_size=4500`) if reverting to `5000` increases worker memory pressure without improving latency.

## 5. Human Approval Block

| Field | Value |
|---|---|
| **Decision** | `[ ] Approved`  /  `[ ] Rejected` |
| **Approver Name / Handle** | `______________________________` |
| **Timestamp (UTC)** | `______________________________` |
| **Notes / Conditions** | `______________________________` |
