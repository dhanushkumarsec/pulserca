# PulseRCA Reasoning Trace — Scenario 3: Kafka Partition Skew

- **Incident ID:** `INC-S3-202612181100`
- **Gate State:** `AWAITING_APPROVAL`
- **Investigation Mode:** `offline`
- **Total Tool Calls:** `21`
- **Audit Verification:** `21 hash-chained entries, 0 writes performed, chain_valid=True`
- **Final Diagnosis:** `kafka_skew` on `orders_raw` — Confidence **0.89 (High)**

## 1. Stage A Signals
| Signal | Component | Metric | Deviation | Baseline | Current | Start TS |
|---|---|---|---|---|---|---|
| `SIG-003` | `orders_raw` | `freshness_lag_sec` | `+175.8σ` | `31.0014` | `1344.2944` | `2026-12-18T07:45:00Z` |
| `SIG-007` | `stg_orders` | `freshness_lag_sec` | `+167.4σ` | `63.5334` | `1312.0998` | `2026-12-18T07:45:00Z` |
| `SIG-001` | `fct_orders` | `freshness_lag_sec` | `+158.3σ` | `110.5741` | `1293.2844` | `2026-12-18T07:45:00Z` |
| `SIG-002` | `mart_revenue_daily` | `freshness_lag_sec` | `+153.8σ` | `148.0702` | `1303.7183` | `2026-12-18T07:45:00Z` |
| `SIG-004` | `orders_raw` | `kafka_consumer_lag` | `+3834.1σ` | `64.1039` | `42647.0951` | `2026-12-18T07:45:00Z` |
| `SIG-006` | `orders_raw_p2` | `kafka_partition_lag` | `+3833.7σ` | `16.2564` | `42599.4244` | `2026-12-18T07:45:00Z` |
| `SIG-005` | `orders_raw` | `kafka_partition_lag` | `+3833.4σ` | `18.4927` | `42599.4244` | `2026-12-18T07:45:00Z` |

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
- H1 finalized as REFUTED (stg_orders.null_rate_customer_id=0.004 (z=0.12), recent_schema_changes=0)
- H2 finalized as REFUTED (fct_orders.duplicate_rate=0.002 (z=-0.04), max_tx_ratio=1.00, deploys=0, configs=0)
- H3 finalized as SUPPORTED (top_partition=orders_raw_p2 avg_lag=23100.9, skew_ratio=1533.9x, max_freshness=1437.7s)
- H4 finalized as REFUTED (source_api.row_count pct_change=-4.3% (z=-0.39), job_failures=0)
- H5 finalized as REFUTED (warehouse_cpu=44.2% (z=-0.29), queue_depth=2.3, sibling_dur_z=-0.16)

| ID | Category | Target | Status | For | Against |
|---|---|---|---|---|---|
| `H1` | `schema_drift` | `source_api` | **REFUTED** | `[]` | `['E3', 'E10']` |
| `H2` | `code_deploy_config` | `transform_orders` | **REFUTED** | `[]` | `['E2', 'E4', 'E11']` |
| `H3` | `kafka_skew` | `orders_raw` | **SUPPORTED** | `['E8', 'E13', 'E15']` | `[]` |
| `H4` | `upstream_data` | `source_api` | **REFUTED** | `[]` | `['E9']` |
| `H5` | `infra_resource` | `warehouse` | **REFUTED** | `[]` | `['E5', 'E6', 'E7']` |

## 3. Tool Calls & Evidence Results
| Step | Evidence ID | Tool | Arguments | Duration (ms) | Result Summary |
|---|---|---|---|---|---|
| 1 | `E1` | `get_lineage` | `{"node":"orders_raw","direction":"both","depth":7}` | 1.408 | Lineage for orders_raw (both, depth=7): upstream=['source_api'], downstream=['orders_raw_p0', 'orders_raw_p1', 'orders_raw_p2', 'orders_raw_p3', 'ingest_orders', 'stg_orders', 'transform_orders', 'fct_orders', 'build_revenue_mart', 'mart_revenue_daily']. |
| 2 | `E2` | `list_changes` | `{"start":"2026-12-17T07:45:00Z","end":"2026-12-18T11:00:00Z"}` | 0.727 | Found 2 change_events in [2026-12-17T07:45:00Z, 2026-12-18T11:00:00Z]. |
| 3 | `E3` | `get_schema_history` | `{"table":"*","start":"2026-12-17T07:45:00Z","end":"2026-12-18T11:00:00Z"}` | 0.929 | Found 0 schema_history events for table='*' in [2026-12-17T07:45:00Z, 2026-12-18T11:00:00Z]. |
| 4 | `E4` | `get_job_runs` | `{"job":"*","start":"2026-12-18T07:00:00Z","end":"2026-12-18T11:00:00Z"}` | 1.877 | Found 80 job_runs for job='*' (0 failures) in [2026-12-18T07:00:00Z, 2026-12-18T11:00:00Z]. |
| 5 | `E5` | `compare_to_baseline` | `{"component":"warehouse","metric":"warehouse_cpu_pct","window":"180m"}` | 61.153 | warehouse.warehouse_cpu_pct over last 180m: current_mean=44.241 vs baseline_median=45.3253 (z=-0.29, -2.3%). |
| 6 | `E6` | `compare_to_baseline` | `{"component":"warehouse","metric":"query_queue_depth","window":"180m"}` | 29.626 | warehouse.query_queue_depth over last 180m: current_mean=2.3204 vs baseline_median=2.0 (z=0.44, +1.2%). |
| 7 | `E7` | `compare_to_baseline` | `{"component":"sync_inventory","metric":"job_duration_sec","window":"180m"}` | 30.877 | sync_inventory.job_duration_sec over last 180m: current_mean=33.0342 vs baseline_median=33.3606 (z=-0.16, -1.0%). |
| 8 | `E8` | `run_select` | `{"sql":"SELECT component, ROUND(AVG(value), 2) AS avg_lag, ROUND(MAX(value), 2) AS max_lag FROM metrics_timeseries WHERE metric = 'kafka_partition_lag' AND component LIKE 'orders_raw_p%' AND ts >= '2026-12-18T07:45:00Z' GROUP BY component ORDER BY avg_lag DESC"}` | 75.885 | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| 9 | `E9` | `compare_to_baseline` | `{"component":"source_api","metric":"row_count","window":"180m"}` | 39.557 | source_api.row_count over last 180m: current_mean=1252.409 vs baseline_median=1315.5401 (z=-0.39, -4.3%). |
| 10 | `E10` | `compare_to_baseline` | `{"component":"stg_orders","metric":"null_rate_customer_id","window":"180m"}` | 33.699 | stg_orders.null_rate_customer_id over last 180m: current_mean=0.0041 vs baseline_median=0.004 (z=0.12, +4.1%). |
| 11 | `E11` | `compare_to_baseline` | `{"component":"fct_orders","metric":"duplicate_rate","window":"180m"}` | 29.618 | fct_orders.duplicate_rate over last 180m: current_mean=0.002 vs baseline_median=0.002 (z=-0.04, -1.9%). |
| 12 | `E12` | `compare_to_baseline` | `{"component":"mart_revenue_daily","metric":"revenue_usd","window":"180m"}` | 36.776 | mart_revenue_daily.revenue_usd over last 180m: current_mean=59900.6115 vs baseline_median=62693.0946 (z=-0.36, -4.2%). |
| 13 | `E13` | `compare_to_baseline` | `{"component":"orders_raw","metric":"freshness_lag_sec","window":"180m"}` | 38.929 | orders_raw.freshness_lag_sec over last 180m: current_mean=852.9806 vs baseline_median=30.5287 (z=257.5, +2704.3%). |
| 14 | `E14` | `search_logs` | `{"component":"source_api","query":"","start":"2026-12-18T07:30:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.916 | Found 0 log entries for component='source_api' (query='', level=ANY). |
| 15 | `E15` | `search_logs` | `{"component":"orders_raw","query":"","start":"2026-12-18T07:30:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.84 | Found 5 log entries for component='orders_raw' (query='', level=ANY). |
| 16 | `E16` | `search_logs` | `{"component":"stg_orders","query":"","start":"2026-12-18T07:30:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.973 | Found 0 log entries for component='stg_orders' (query='', level=ANY). |
| 17 | `E17` | `search_logs` | `{"component":"transform_orders","query":"","start":"2026-12-18T07:30:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.995 | Found 3 log entries for component='transform_orders' (query='', level=ANY). |
| 18 | `E18` | `search_logs` | `{"component":"fct_orders","query":"","start":"2026-12-18T07:30:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.783 | Found 0 log entries for component='fct_orders' (query='', level=ANY). |
| 19 | `E19` | `search_logs` | `{"component":"warehouse","query":"","start":"2026-12-18T07:30:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.074 | Found 0 log entries for component='warehouse' (query='', level=ANY). |
| 20 | `E20` | `search_logs` | `{"component":"ingest_orders","query":"","start":"2026-12-18T07:30:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.924 | Found 3 log entries for component='ingest_orders' (query='', level=ANY). |

## 4. Final Diagnosis & Stage D Recommendations
- **Summary:** Kafka hot-partition skew concentrated traffic onto orders_raw_p2, growing lag on a single partition and breaching downstream freshness SLA ([E13], [E15], [E8]).
- **Root Cause:** Hot-key partition skew on orders_raw_p2 overloaded single-partition consumption while sibling partitions remained near zero ([E8], [E15]).
- **Where:** `orders_raw` (`orders_raw`)
- **Why:** Starting around 2026-12-18T07:45:00Z, hot-key skew overloaded orders_raw_p2 ([E8], [E15]), driving orders_raw and downstream mart_revenue_daily freshness_lag_sec past the 600s SLA ([E13], [E1]).
- **Confidence Rationale:** Rubric=0.89 (sources=0.24 [2 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 0.89 (High).
- **Proposed Actions:** 2 ranked advisory action(s) (0 executed)
