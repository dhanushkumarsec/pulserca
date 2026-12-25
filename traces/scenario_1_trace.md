# PulseRCA Reasoning Trace — Scenario 1: Upstream Schema Drift

- **Incident ID:** `INC-S1-202612181100`
- **Gate State:** `AWAITING_APPROVAL`
- **Investigation Mode:** `offline`
- **Total Tool Calls:** `21`
- **Audit Verification:** `21 hash-chained entries, 0 writes performed, chain_valid=True`
- **Final Diagnosis:** `schema_drift` on `source_api` — Confidence **1.00 (High)**

## 1. Stage A Signals
| Signal | Component | Metric | Deviation | Baseline | Current | Start TS |
|---|---|---|---|---|---|---|
| `SIG-003` | `stg_orders` | `null_rate_customer_id` | `+329.4σ` | `0.0039` | `0.985` | `2026-12-18T08:01:00Z` |
| `SIG-002` | `mart_revenue_daily` | `row_count` | `-35.1σ` | `1340.5714` | `163.507` | `2026-12-18T08:02:00Z` |
| `SIG-001` | `mart_revenue_daily` | `revenue_usd` | `-31.2σ` | `64882.2927` | `7930.0902` | `2026-12-18T08:02:00Z` |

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
- H1 (schema_drift) gained supporting evidence E2
- H2 (code_deploy_config) gained disconfirming evidence E2

### After Step 3: get_schema_history -> E3
- H1 (schema_drift) gained supporting evidence E3

### After Step 4: get_job_runs -> E4
- H2 (code_deploy_config) gained disconfirming evidence E4

### After Step 5: compare_to_baseline -> E5
- H5 (infra_resource) gained disconfirming evidence E5

### After Step 6: compare_to_baseline -> E6
- H5 (infra_resource) gained disconfirming evidence E6

### After Step 7: compare_to_baseline -> E7
- H5 (infra_resource) gained disconfirming evidence E7

### After Step 8: run_select -> E8
- H3 (kafka_skew) gained disconfirming evidence E8

### After Step 9: compare_to_baseline -> E9
- H4 (upstream_data) gained disconfirming evidence E9

### After Step 10: compare_to_baseline -> E10
- H1 (schema_drift) gained supporting evidence E10

### After Step 11: compare_to_baseline -> E11
- H2 (code_deploy_config) gained disconfirming evidence E11

### After Step 13: compare_to_baseline -> E13
- H3 (kafka_skew) gained disconfirming evidence E13

### After Step 14: search_logs -> E14
- H1 (schema_drift) gained supporting evidence E14

### After Step 16: search_logs -> E16
- H1 (schema_drift) gained supporting evidence E16

### Final Hypothesis Board Evaluation
- H1 finalized as SUPPORTED (stg_orders.null_rate_customer_id=0.972 (z=816.14), recent_schema_changes=2)
- H2 finalized as REFUTED (fct_orders.duplicate_rate=0.002 (z=-0.04), max_tx_ratio=1.00, deploys=0, configs=0)
- H3 finalized as REFUTED (top_partition=orders_raw_p1 avg_lag=16.5, skew_ratio=1.1x, max_freshness=40.4s)
- H4 finalized as REFUTED (source_api.row_count pct_change=-4.6% (z=-0.43), job_failures=0)
- H5 finalized as REFUTED (warehouse_cpu=44.5% (z=-0.22), queue_depth=2.3, sibling_dur_z=-0.04)

| ID | Category | Target | Status | For | Against |
|---|---|---|---|---|---|
| `H1` | `schema_drift` | `source_api` | **SUPPORTED** | `['E2', 'E3', 'E10', 'E14', 'E16']` | `[]` |
| `H2` | `code_deploy_config` | `transform_orders` | **REFUTED** | `[]` | `['E2', 'E4', 'E11']` |
| `H3` | `kafka_skew` | `orders_raw` | **REFUTED** | `[]` | `['E8', 'E13']` |
| `H4` | `upstream_data` | `source_api` | **REFUTED** | `[]` | `['E9']` |
| `H5` | `infra_resource` | `warehouse` | **REFUTED** | `[]` | `['E5', 'E6', 'E7']` |

## 3. Tool Calls & Evidence Results
| Step | Evidence ID | Tool | Arguments | Duration (ms) | Result Summary |
|---|---|---|---|---|---|
| 1 | `E1` | `get_lineage` | `{"node":"stg_orders","direction":"both","depth":7}` | 0.94 | Lineage for stg_orders (both, depth=7): upstream=['ingest_orders', 'orders_raw', 'warehouse', 'source_api'], downstream=['transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| 2 | `E2` | `list_changes` | `{"start":"2026-12-17T08:01:00Z","end":"2026-12-18T11:00:00Z"}` | 0.662 | Found 3 change_events in [2026-12-17T08:01:00Z, 2026-12-18T11:00:00Z]. |
| 3 | `E3` | `get_schema_history` | `{"table":"*","start":"2026-12-17T08:01:00Z","end":"2026-12-18T11:00:00Z"}` | 0.629 | Found 2 schema_history events for table='*' in [2026-12-17T08:01:00Z, 2026-12-18T11:00:00Z]. |
| 4 | `E4` | `get_job_runs` | `{"job":"*","start":"2026-12-18T07:16:00Z","end":"2026-12-18T11:00:00Z"}` | 2.273 | Found 75 job_runs for job='*' (0 failures) in [2026-12-18T07:16:00Z, 2026-12-18T11:00:00Z]. |
| 5 | `E5` | `compare_to_baseline` | `{"component":"warehouse","metric":"warehouse_cpu_pct","window":"180m"}` | 36.635 | warehouse.warehouse_cpu_pct over last 180m: current_mean=44.4958 vs baseline_median=45.2451 (z=-0.22, -1.7%). |
| 6 | `E6` | `compare_to_baseline` | `{"component":"warehouse","metric":"query_queue_depth","window":"180m"}` | 36.458 | warehouse.query_queue_depth over last 180m: current_mean=2.3149 vs baseline_median=2.0 (z=0.21, +0.6%). |
| 7 | `E7` | `compare_to_baseline` | `{"component":"sync_inventory","metric":"job_duration_sec","window":"180m"}` | 30.713 | sync_inventory.job_duration_sec over last 180m: current_mean=33.2451 vs baseline_median=33.3264 (z=-0.04, -0.4%). |
| 8 | `E8` | `run_select` | `{"sql":"SELECT component, ROUND(AVG(value), 2) AS avg_lag, ROUND(MAX(value), 2) AS max_lag FROM metrics_timeseries WHERE metric = 'kafka_partition_lag' AND component LIKE 'orders_raw_p%' AND ts >= '2026-12-18T08:01:00Z' GROUP BY component ORDER BY avg_lag DESC"}` | 98.507 | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| 9 | `E9` | `compare_to_baseline` | `{"component":"source_api","metric":"row_count","window":"180m"}` | 23.16 | source_api.row_count over last 180m: current_mean=1250.3665 vs baseline_median=1317.9768 (z=-0.43, -4.6%). |
| 10 | `E10` | `compare_to_baseline` | `{"component":"stg_orders","metric":"null_rate_customer_id","window":"180m"}` | 66.527 | stg_orders.null_rate_customer_id over last 180m: current_mean=0.972 vs baseline_median=0.004 (z=816.14, +24532.1%). |
| 11 | `E11` | `compare_to_baseline` | `{"component":"fct_orders","metric":"duplicate_rate","window":"180m"}` | 26.318 | fct_orders.duplicate_rate over last 180m: current_mean=0.002 vs baseline_median=0.002 (z=-0.04, -1.3%). |
| 12 | `E12` | `compare_to_baseline` | `{"component":"mart_revenue_daily","metric":"revenue_usd","window":"180m"}` | 29.164 | mart_revenue_daily.revenue_usd over last 180m: current_mean=7790.3479 vs baseline_median=62800.9693 (z=-7.3, -87.6%). |
| 13 | `E13` | `compare_to_baseline` | `{"component":"orders_raw","metric":"freshness_lag_sec","window":"180m"}` | 26.896 | orders_raw.freshness_lag_sec over last 180m: current_mean=30.4105 vs baseline_median=30.5578 (z=-0.05, -0.6%). |
| 14 | `E14` | `search_logs` | `{"component":"source_api","query":"","start":"2026-12-18T07:46:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.215 | Found 5 log entries for component='source_api' (query='', level=ANY). |
| 15 | `E15` | `search_logs` | `{"component":"orders_raw","query":"","start":"2026-12-18T07:46:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.135 | Found 0 log entries for component='orders_raw' (query='', level=ANY). |
| 16 | `E16` | `search_logs` | `{"component":"stg_orders","query":"","start":"2026-12-18T07:46:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.87 | Found 5 log entries for component='stg_orders' (query='', level=ANY). |
| 17 | `E17` | `search_logs` | `{"component":"transform_orders","query":"","start":"2026-12-18T07:46:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.235 | Found 3 log entries for component='transform_orders' (query='', level=ANY). |
| 18 | `E18` | `search_logs` | `{"component":"fct_orders","query":"","start":"2026-12-18T07:46:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.861 | Found 0 log entries for component='fct_orders' (query='', level=ANY). |
| 19 | `E19` | `search_logs` | `{"component":"warehouse","query":"","start":"2026-12-18T07:46:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.098 | Found 0 log entries for component='warehouse' (query='', level=ANY). |
| 20 | `E20` | `search_logs` | `{"component":"ingest_orders","query":"","start":"2026-12-18T07:46:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.912 | Found 3 log entries for component='ingest_orders' (query='', level=ANY). |

## 4. Final Diagnosis & Stage D Recommendations
- **Summary:** Upstream schema drift at source_api renamed 'customer_id', causing null_rate_customer_id to spike in stg_orders and mart_revenue_daily revenue to drop ([E10], [E14], [E16], [E2], [E3]).
- **Root Cause:** Upstream schema drift in source_api broke field 'customer_id' without downstream contract migration ([E2], [E3], [E14]).
- **Where:** `source_api` (`source_api -> orders_raw -> ingest_orders -> stg_orders`)
- **Why:** At 2026-12-18T07:57:00Z, source_api emitted a breaking schema change for 'customer_id' ([E2], [E3]); stg_orders mapped missing 'customer_id' to NULL ([E10], [E16]), causing downstream mart_revenue_daily revenue to drop ([E12], [E1]).
- **Confidence Rationale:** Rubric=1.00 (sources=0.35 [3 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).
- **Proposed Actions:** 2 ranked advisory action(s) (0 executed)
