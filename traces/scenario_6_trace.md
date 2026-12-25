# PulseRCA Reasoning Trace — Scenario 6: Ambiguous Overlapping Signals

- **Incident ID:** `INC-S6-202612181100`
- **Gate State:** `AWAITING_APPROVAL`
- **Investigation Mode:** `offline`
- **Total Tool Calls:** `21`
- **Audit Verification:** `21 hash-chained entries, 0 writes performed, chain_valid=True`
- **Final Diagnosis:** `ambiguous` on `orders_raw` — Confidence **0.32 (Low)**

## 1. Stage A Signals
| Signal | Component | Metric | Deviation | Baseline | Current | Start TS |
|---|---|---|---|---|---|---|
| `SIG-006` | `transform_orders` | `job_duration_sec` | `+8.7σ` | `77.7387` | `102.0314` | `2026-12-18T08:41:00Z` |
| `SIG-002` | `orders_raw` | `kafka_consumer_lag` | `+8.3σ` | `65.3098` | `123.9377` | `2026-12-18T08:42:00Z` |
| `SIG-001` | `orders_raw` | `freshness_lag_sec` | `+7.4σ` | `30.9` | `83.3143` | `2026-12-18T08:41:00Z` |
| `SIG-007` | `warehouse` | `warehouse_cpu_pct` | `+4.8σ` | `45.4383` | `63.7232` | `2026-12-18T08:42:00Z` |
| `SIG-005` | `orders_raw_p2` | `kafka_partition_lag` | `+4.1σ` | `16.1591` | `49.5601` | `2026-12-18T10:37:00Z` |
| `SIG-003` | `orders_raw` | `kafka_partition_lag` | `+3.9σ` | `18.8052` | `49.5804` | `2026-12-18T10:38:00Z` |
| `SIG-004` | `orders_raw_p1` | `kafka_partition_lag` | `+3.3σ` | `17.3661` | `43.7132` | `2026-12-18T10:39:00Z` |

## 2. Hypothesis Board Evolution
### Initial Hypothesis Board (Pre-Tool Calls)
- Initialized >=3 competing hypotheses across data, code/config, schema, kafka, and infra categories.

| ID | Category | Target | Status | For | Against |
|---|---|---|---|---|---|
| `H1` | `schema_drift` | `source_api` | **OPEN** | `[]` | `[]` |
| `H2` | `code_deploy_config` | `transform_orders` | **OPEN** | `[]` | `[]` |
| `H3` | `kafka_skew` | `orders_raw` | **OPEN** | `[]` | `[]` |
| `H4` | `upstream_data` | `source_api` | **OPEN** | `[]` | `[]` |
| `H5` | `infra_resource` | `warehouse` | **OPEN** | `[]` | `[]` |

### After Step 2: list_changes -> E2
- H2 (code_deploy_config) gained supporting evidence E2

### After Step 3: get_schema_history -> E3
- H1 (schema_drift) gained disconfirming evidence E3

### After Step 4: get_job_runs -> E4
- H2 (code_deploy_config) gained disconfirming evidence E4

### After Step 5: compare_to_baseline -> E5
- H5 (infra_resource) gained disconfirming evidence E5

### After Step 6: compare_to_baseline -> E6
- H5 (infra_resource) gained disconfirming evidence E6

### After Step 7: compare_to_baseline -> E7
- H5 (infra_resource) gained disconfirming evidence E7

### After Step 8: run_select -> E8
- H3 (kafka_skew) gained supporting evidence E8

### After Step 9: compare_to_baseline -> E9
- H4 (upstream_data) gained disconfirming evidence E9

### After Step 10: compare_to_baseline -> E10
- H1 (schema_drift) gained disconfirming evidence E10

### After Step 11: compare_to_baseline -> E11
- H2 (code_deploy_config) gained disconfirming evidence E11

### After Step 13: compare_to_baseline -> E13
- H3 (kafka_skew) gained supporting evidence E13

### After Step 15: search_logs -> E15
- H3 (kafka_skew) gained supporting evidence E15

### Final Hypothesis Board Evaluation
- H1 finalized as REFUTED (stg_orders.null_rate_customer_id=0.004 (z=-0.19), recent_schema_changes=0)
- H2 finalized as OPEN (fct_orders.duplicate_rate=0.002 (z=-0.04), max_tx_ratio=0.99, deploys=0, configs=1)
- H3 finalized as OPEN (top_partition=orders_raw_p2 avg_lag=45.5, skew_ratio=3.0x, max_freshness=106.4s)
- H4 finalized as REFUTED (source_api.row_count pct_change=-4.2% (z=-0.4), job_failures=0)
- H5 finalized as REFUTED (warehouse_cpu=58.4% (z=3.85), queue_depth=2.2, sibling_dur_z=-0.16)

| ID | Category | Target | Status | For | Against |
|---|---|---|---|---|---|
| `H1` | `schema_drift` | `source_api` | **REFUTED** | `[]` | `['E3', 'E10']` |
| `H2` | `code_deploy_config` | `transform_orders` | **OPEN** | `['E2']` | `['E4', 'E11']` |
| `H3` | `kafka_skew` | `orders_raw` | **OPEN** | `['E8', 'E13', 'E15']` | `[]` |
| `H4` | `upstream_data` | `source_api` | **REFUTED** | `[]` | `['E9']` |
| `H5` | `infra_resource` | `warehouse` | **REFUTED** | `[]` | `['E5', 'E6', 'E7']` |

## 3. Tool Calls & Evidence Results
| Step | Evidence ID | Tool | Arguments | Duration (ms) | Result Summary |
|---|---|---|---|---|---|
| 1 | `E1` | `get_lineage` | `{"node":"transform_orders","direction":"both","depth":7}` | 0.837 | Lineage for transform_orders (both, depth=7): upstream=['stg_orders', 'warehouse', 'ingest_orders', 'orders_raw', 'source_api'], downstream=['fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| 2 | `E2` | `list_changes` | `{"start":"2026-12-17T08:41:00Z","end":"2026-12-18T11:00:00Z"}` | 0.687 | Found 3 change_events in [2026-12-17T08:41:00Z, 2026-12-18T11:00:00Z]. |
| 3 | `E3` | `get_schema_history` | `{"table":"*","start":"2026-12-17T08:41:00Z","end":"2026-12-18T11:00:00Z"}` | 0.609 | Found 0 schema_history events for table='*' in [2026-12-17T08:41:00Z, 2026-12-18T11:00:00Z]. |
| 4 | `E4` | `get_job_runs` | `{"job":"*","start":"2026-12-18T07:56:00Z","end":"2026-12-18T11:00:00Z"}` | 1.814 | Found 60 job_runs for job='*' (0 failures) in [2026-12-18T07:56:00Z, 2026-12-18T11:00:00Z]. |
| 5 | `E5` | `compare_to_baseline` | `{"component":"warehouse","metric":"warehouse_cpu_pct","window":"180m"}` | 75.834 | warehouse.warehouse_cpu_pct over last 180m: current_mean=58.3715 vs baseline_median=45.034 (z=3.85, +29.6%). |
| 6 | `E6` | `compare_to_baseline` | `{"component":"warehouse","metric":"query_queue_depth","window":"180m"}` | 42.141 | warehouse.query_queue_depth over last 180m: current_mean=2.1713 vs baseline_median=2.0 (z=0.12, -6.2%). |
| 7 | `E7` | `compare_to_baseline` | `{"component":"sync_inventory","metric":"job_duration_sec","window":"180m"}` | 29.994 | sync_inventory.job_duration_sec over last 180m: current_mean=33.063 vs baseline_median=33.3876 (z=-0.16, -1.0%). |
| 8 | `E8` | `run_select` | `{"sql":"SELECT component, ROUND(AVG(value), 2) AS avg_lag, ROUND(MAX(value), 2) AS max_lag FROM metrics_timeseries WHERE metric = 'kafka_partition_lag' AND component LIKE 'orders_raw_p%' AND ts >= '2026-12-18T08:41:00Z' GROUP BY component ORDER BY avg_lag DESC"}` | 78.214 | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| 9 | `E9` | `compare_to_baseline` | `{"component":"source_api","metric":"row_count","window":"180m"}` | 37.16 | source_api.row_count over last 180m: current_mean=1253.9597 vs baseline_median=1315.8914 (z=-0.4, -4.2%). |
| 10 | `E10` | `compare_to_baseline` | `{"component":"stg_orders","metric":"null_rate_customer_id","window":"180m"}` | 35.261 | stg_orders.null_rate_customer_id over last 180m: current_mean=0.0039 vs baseline_median=0.0041 (z=-0.19, -4.6%). |
| 11 | `E11` | `compare_to_baseline` | `{"component":"fct_orders","metric":"duplicate_rate","window":"180m"}` | 36.001 | fct_orders.duplicate_rate over last 180m: current_mean=0.002 vs baseline_median=0.002 (z=-0.04, -3.1%). |
| 12 | `E12` | `compare_to_baseline` | `{"component":"mart_revenue_daily","metric":"revenue_usd","window":"180m"}` | 31.917 | mart_revenue_daily.revenue_usd over last 180m: current_mean=59846.6915 vs baseline_median=62990.1716 (z=-0.42, -4.3%). |
| 13 | `E13` | `compare_to_baseline` | `{"component":"orders_raw","metric":"freshness_lag_sec","window":"180m"}` | 34.636 | orders_raw.freshness_lag_sec over last 180m: current_mean=70.2948 vs baseline_median=30.4959 (z=12.91, +129.8%). |
| 14 | `E14` | `search_logs` | `{"component":"source_api","query":"","start":"2026-12-18T08:26:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.998 | Found 0 log entries for component='source_api' (query='', level=ANY). |
| 15 | `E15` | `search_logs` | `{"component":"orders_raw","query":"","start":"2026-12-18T08:26:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.11 | Found 3 log entries for component='orders_raw' (query='', level=ANY). |
| 16 | `E16` | `search_logs` | `{"component":"stg_orders","query":"","start":"2026-12-18T08:26:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.818 | Found 0 log entries for component='stg_orders' (query='', level=ANY). |
| 17 | `E17` | `search_logs` | `{"component":"transform_orders","query":"","start":"2026-12-18T08:26:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.897 | Found 5 log entries for component='transform_orders' (query='', level=ANY). |
| 18 | `E18` | `search_logs` | `{"component":"fct_orders","query":"","start":"2026-12-18T08:26:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.855 | Found 0 log entries for component='fct_orders' (query='', level=ANY). |
| 19 | `E19` | `search_logs` | `{"component":"warehouse","query":"","start":"2026-12-18T08:26:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.85 | Found 0 log entries for component='warehouse' (query='', level=ANY). |
| 20 | `E20` | `search_logs` | `{"component":"ingest_orders","query":"","start":"2026-12-18T08:26:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.5 | Found 2 log entries for component='ingest_orders' (query='', level=ANY). |

## 4. Final Diagnosis & Stage D Recommendations
- **Summary:** Inconclusive incident with overlapping weak signals across orders_raw and transform_orders; evidence is insufficient to confirm a single root cause ([E13], [E15], [E2], [E8]).
- **Root Cause:** Ambiguous: competing unrefuted hypotheses remain open — minor config change on transform_orders and mild oscillating consumer lag on orders_raw ([E13], [E15], [E2], [E8]).
- **Where:** `orders_raw` (`orders_raw -> ingest_orders -> stg_orders -> transform_orders`)
- **Why:** Around 2026-12-18T08:41:00Z, overlapping weak signals appeared without strong multi-modal confirmation or SLA failure ([E13], [E15], [E2], [E8]); additional telemetry is needed.
- **Confidence Rationale:** Rubric=0.32 (sources=0.35 [3 modalities], temporal=0.05, refuted=0.15 [3/4], mechanism=0.05; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.28) -> 0.32 (Low).
- **Proposed Actions:** 2 ranked advisory action(s) (0 executed)
