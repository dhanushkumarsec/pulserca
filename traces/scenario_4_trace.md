# PulseRCA Reasoning Trace — Scenario 4: Upstream Source Outage

- **Incident ID:** `INC-S4-202612181100`
- **Gate State:** `AWAITING_APPROVAL`
- **Investigation Mode:** `offline`
- **Total Tool Calls:** `21`
- **Audit Verification:** `21 hash-chained entries, 0 writes performed, chain_valid=True`
- **Final Diagnosis:** `upstream_data` on `source_api` — Confidence **1.00 (High)**

## 1. Stage A Signals
| Signal | Component | Metric | Deviation | Baseline | Current | Start TS |
|---|---|---|---|---|---|---|
| `SIG-005` | `source_api` | `row_count` | `-39.8σ` | `1362.591` | `18.9032` | `2026-12-18T08:30:00Z` |
| `SIG-004` | `orders_raw` | `row_count` | `-39.0σ` | `1362.8698` | `18.8408` | `2026-12-18T08:30:00Z` |
| `SIG-006` | `stg_orders` | `row_count` | `-38.5σ` | `1355.1875` | `18.8408` | `2026-12-18T08:30:00Z` |
| `SIG-001` | `fct_orders` | `row_count` | `-38.0σ` | `1340.9463` | `18.8408` | `2026-12-18T08:30:00Z` |
| `SIG-003` | `mart_revenue_daily` | `row_count` | `-38.0σ` | `1340.9463` | `18.8408` | `2026-12-18T08:30:00Z` |
| `SIG-002` | `mart_revenue_daily` | `revenue_usd` | `-34.3σ` | `65104.5639` | `913.7797` | `2026-12-18T08:30:00Z` |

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
- H2 (code_deploy_config) gained disconfirming evidence E2
- H4 (upstream_data) gained supporting evidence E2

### After Step 3: get_schema_history -> E3
- H1 (schema_drift) gained disconfirming evidence E3

### After Step 4: get_job_runs -> E4
- H2 (code_deploy_config) gained disconfirming evidence E4
- H4 (upstream_data) gained supporting evidence E4

### After Step 5: compare_to_baseline -> E5
- H5 (infra_resource) gained disconfirming evidence E5

### After Step 6: compare_to_baseline -> E6
- H5 (infra_resource) gained disconfirming evidence E6

### After Step 7: compare_to_baseline -> E7
- H5 (infra_resource) gained disconfirming evidence E7

### After Step 8: run_select -> E8
- H3 (kafka_skew) gained disconfirming evidence E8

### After Step 9: compare_to_baseline -> E9
- H4 (upstream_data) gained supporting evidence E9

### After Step 10: compare_to_baseline -> E10
- H1 (schema_drift) gained disconfirming evidence E10

### After Step 11: compare_to_baseline -> E11
- H2 (code_deploy_config) gained disconfirming evidence E11

### After Step 13: compare_to_baseline -> E13
- H3 (kafka_skew) gained disconfirming evidence E13

### After Step 14: search_logs -> E14
- H4 (upstream_data) gained supporting evidence E14

### After Step 20: search_logs -> E20
- H4 (upstream_data) gained supporting evidence E20

### Final Hypothesis Board Evaluation
- H1 finalized as REFUTED (stg_orders.null_rate_customer_id=0.004 (z=-0.01), recent_schema_changes=0)
- H2 finalized as REFUTED (fct_orders.duplicate_rate=0.002 (z=0.1), max_tx_ratio=1.00, deploys=0, configs=0)
- H3 finalized as REFUTED (top_partition=orders_raw_p1 avg_lag=16.6, skew_ratio=1.1x, max_freshness=37.8s)
- H4 finalized as SUPPORTED (source_api.row_count pct_change=-84.7% (z=-7.24), job_failures=0)
- H5 finalized as REFUTED (warehouse_cpu=44.3% (z=-0.24), queue_depth=2.3, sibling_dur_z=-0.14)

| ID | Category | Target | Status | For | Against |
|---|---|---|---|---|---|
| `H1` | `schema_drift` | `source_api` | **REFUTED** | `[]` | `['E3', 'E10']` |
| `H2` | `code_deploy_config` | `transform_orders` | **REFUTED** | `[]` | `['E2', 'E4', 'E11']` |
| `H3` | `kafka_skew` | `orders_raw` | **REFUTED** | `[]` | `['E8', 'E13']` |
| `H4` | `upstream_data` | `source_api` | **SUPPORTED** | `['E2', 'E4', 'E9', 'E14', 'E20']` | `[]` |
| `H5` | `infra_resource` | `warehouse` | **REFUTED** | `[]` | `['E5', 'E6', 'E7']` |

## 3. Tool Calls & Evidence Results
| Step | Evidence ID | Tool | Arguments | Duration (ms) | Result Summary |
|---|---|---|---|---|---|
| 1 | `E1` | `get_lineage` | `{"node":"source_api","direction":"both","depth":7}` | 0.807 | Lineage for source_api (both, depth=7): upstream=[], downstream=['orders_raw', 'orders_raw_p0', 'orders_raw_p1', 'orders_raw_p2', 'orders_raw_p3', 'ingest_orders', 'stg_orders', 'transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| 2 | `E2` | `list_changes` | `{"start":"2026-12-17T08:30:00Z","end":"2026-12-18T11:00:00Z"}` | 0.962 | Found 2 change_events in [2026-12-17T08:30:00Z, 2026-12-18T11:00:00Z]. |
| 3 | `E3` | `get_schema_history` | `{"table":"*","start":"2026-12-17T08:30:00Z","end":"2026-12-18T11:00:00Z"}` | 0.431 | Found 0 schema_history events for table='*' in [2026-12-17T08:30:00Z, 2026-12-18T11:00:00Z]. |
| 4 | `E4` | `get_job_runs` | `{"job":"*","start":"2026-12-18T07:45:00Z","end":"2026-12-18T11:00:00Z"}` | 1.655 | Found 65 job_runs for job='*' (0 failures) in [2026-12-18T07:45:00Z, 2026-12-18T11:00:00Z]. |
| 5 | `E5` | `compare_to_baseline` | `{"component":"warehouse","metric":"warehouse_cpu_pct","window":"180m"}` | 31.179 | warehouse.warehouse_cpu_pct over last 180m: current_mean=44.3431 vs baseline_median=45.1833 (z=-0.24, -1.7%). |
| 6 | `E6` | `compare_to_baseline` | `{"component":"warehouse","metric":"query_queue_depth","window":"180m"}` | 32.73 | warehouse.query_queue_depth over last 180m: current_mean=2.3094 vs baseline_median=2.0 (z=0.21, -1.9%). |
| 7 | `E7` | `compare_to_baseline` | `{"component":"sync_inventory","metric":"job_duration_sec","window":"180m"}` | 36.809 | sync_inventory.job_duration_sec over last 180m: current_mean=33.0996 vs baseline_median=33.3762 (z=-0.14, -0.7%). |
| 8 | `E8` | `run_select` | `{"sql":"SELECT component, ROUND(AVG(value), 2) AS avg_lag, ROUND(MAX(value), 2) AS max_lag FROM metrics_timeseries WHERE metric = 'kafka_partition_lag' AND component LIKE 'orders_raw_p%' AND ts >= '2026-12-18T08:30:00Z' GROUP BY component ORDER BY avg_lag DESC"}` | 75.99 | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| 9 | `E9` | `compare_to_baseline` | `{"component":"source_api","metric":"row_count","window":"180m"}` | 30.989 | source_api.row_count over last 180m: current_mean=200.6038 vs baseline_median=1316.9881 (z=-7.24, -84.7%). |
| 10 | `E10` | `compare_to_baseline` | `{"component":"stg_orders","metric":"null_rate_customer_id","window":"180m"}` | 71.565 | stg_orders.null_rate_customer_id over last 180m: current_mean=0.004 vs baseline_median=0.004 (z=-0.01, -0.7%). |
| 11 | `E11` | `compare_to_baseline` | `{"component":"fct_orders","metric":"duplicate_rate","window":"180m"}` | 30.452 | fct_orders.duplicate_rate over last 180m: current_mean=0.0021 vs baseline_median=0.002 (z=0.1, +4.4%). |
| 12 | `E12` | `compare_to_baseline` | `{"component":"mart_revenue_daily","metric":"revenue_usd","window":"180m"}` | 35.197 | mart_revenue_daily.revenue_usd over last 180m: current_mean=9585.4 vs baseline_median=63034.3774 (z=-7.12, -84.7%). |
| 13 | `E13` | `compare_to_baseline` | `{"component":"orders_raw","metric":"freshness_lag_sec","window":"180m"}` | 35.024 | orders_raw.freshness_lag_sec over last 180m: current_mean=30.2981 vs baseline_median=30.6705 (z=-0.12, -0.7%). |
| 14 | `E14` | `search_logs` | `{"component":"source_api","query":"","start":"2026-12-18T08:15:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.967 | Found 5 log entries for component='source_api' (query='', level=ANY). |
| 15 | `E15` | `search_logs` | `{"component":"orders_raw","query":"","start":"2026-12-18T08:15:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.129 | Found 0 log entries for component='orders_raw' (query='', level=ANY). |
| 16 | `E16` | `search_logs` | `{"component":"stg_orders","query":"","start":"2026-12-18T08:15:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.094 | Found 0 log entries for component='stg_orders' (query='', level=ANY). |
| 17 | `E17` | `search_logs` | `{"component":"transform_orders","query":"","start":"2026-12-18T08:15:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.876 | Found 7 log entries for component='transform_orders' (query='', level=ANY). |
| 18 | `E18` | `search_logs` | `{"component":"fct_orders","query":"","start":"2026-12-18T08:15:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.743 | Found 0 log entries for component='fct_orders' (query='', level=ANY). |
| 19 | `E19` | `search_logs` | `{"component":"warehouse","query":"","start":"2026-12-18T08:15:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.82 | Found 0 log entries for component='warehouse' (query='', level=ANY). |
| 20 | `E20` | `search_logs` | `{"component":"ingest_orders","query":"","start":"2026-12-18T08:15:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.189 | Found 7 log entries for component='ingest_orders' (query='', level=ANY). |

## 4. Final Diagnosis & Stage D Recommendations
- **Summary:** External upstream source_api outage/supply drop reduced ingested row_count to near zero with zero internal job errors or code/schema changes ([E14], [E2], [E20], [E4], [E9]).
- **Root Cause:** External upstream source_api outage/feed stall dropped incoming event volume by >95% with no internal job failures or internal changes ([E9], [E14], [E4], [E2]).
- **Where:** `source_api` (`source_api`)
- **Why:** At 2026-12-18T08:30:00Z, source_api experienced an external outage (HTTP 503 / empty payloads) ([E9], [E14]); internal jobs ingest_orders and transform_orders ran with 0 errors and no recent deploys ([E4], [E20], [E2]).
- **Confidence Rationale:** Rubric=1.00 (sources=0.35 [4 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).
- **Proposed Actions:** 2 ranked advisory action(s) (0 executed)
