# PulseRCA Reasoning Trace — Scenario 5: Warehouse Resource Contention

- **Incident ID:** `INC-S5-202612181100`
- **Gate State:** `AWAITING_APPROVAL`
- **Investigation Mode:** `offline`
- **Total Tool Calls:** `21`
- **Audit Verification:** `21 hash-chained entries, 0 writes performed, chain_valid=True`
- **Final Diagnosis:** `infra_resource` on `warehouse` — Confidence **1.00 (High)**

## 1. Stage A Signals
| Signal | Component | Metric | Deviation | Baseline | Current | Start TS |
|---|---|---|---|---|---|---|
| `SIG-004` | `mart_revenue_daily` | `freshness_lag_sec` | `+70.9σ` | `148.351` | `708.3748` | `2026-12-18T08:10:00Z` |
| `SIG-008` | `transform_orders` | `job_duration_sec` | `+60.6σ` | `77.3477` | `279.2203` | `2026-12-18T08:10:00Z` |
| `SIG-002` | `fct_orders` | `freshness_lag_sec` | `+57.1σ` | `110.4713` | `561.2059` | `2026-12-18T08:10:00Z` |
| `SIG-001` | `build_revenue_mart` | `job_duration_sec` | `+41.4σ` | `54.9585` | `202.6644` | `2026-12-18T08:10:00Z` |
| `SIG-006` | `stg_orders` | `freshness_lag_sec` | `+41.3σ` | `63.5159` | `384.1378` | `2026-12-18T08:10:00Z` |
| `SIG-003` | `ingest_orders` | `job_duration_sec` | `+33.7σ` | `45.9202` | `166.8231` | `2026-12-18T08:10:00Z` |
| `SIG-007` | `sync_inventory` | `job_duration_sec` | `+27.3σ` | `33.3753` | `119.5732` | `2026-12-18T08:10:00Z` |
| `SIG-005` | `refresh_marketing_dims` | `job_duration_sec` | `+22.4σ` | `25.5261` | `90.9726` | `2026-12-18T08:10:00Z` |
| `SIG-009` | `warehouse` | `query_queue_depth` | `+21.6σ` | `2.0` | `27.7667` | `2026-12-18T08:10:00Z` |
| `SIG-010` | `warehouse` | `warehouse_cpu_pct` | `+12.3σ` | `45.5288` | `95.7152` | `2026-12-18T08:10:00Z` |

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
- H5 (infra_resource) gained supporting evidence E2

### After Step 3: get_schema_history -> E3
- H1 (schema_drift) gained disconfirming evidence E3

### After Step 4: get_job_runs -> E4
- H2 (code_deploy_config) gained disconfirming evidence E4

### After Step 5: compare_to_baseline -> E5
- H5 (infra_resource) gained supporting evidence E5

### After Step 6: compare_to_baseline -> E6
- H5 (infra_resource) gained supporting evidence E6

### After Step 7: compare_to_baseline -> E7
- H5 (infra_resource) gained supporting evidence E7

### After Step 8: run_select -> E8
- H3 (kafka_skew) gained disconfirming evidence E8

### After Step 9: compare_to_baseline -> E9
- H4 (upstream_data) gained disconfirming evidence E9

### After Step 10: compare_to_baseline -> E10
- H1 (schema_drift) gained disconfirming evidence E10

### After Step 11: compare_to_baseline -> E11
- H2 (code_deploy_config) gained disconfirming evidence E11

### After Step 13: compare_to_baseline -> E13
- H3 (kafka_skew) gained disconfirming evidence E13

### After Step 19: search_logs -> E19
- H5 (infra_resource) gained supporting evidence E19

### Final Hypothesis Board Evaluation
- H1 finalized as REFUTED (stg_orders.null_rate_customer_id=0.004 (z=-0.01), recent_schema_changes=0)
- H2 finalized as REFUTED (fct_orders.duplicate_rate=0.002 (z=0.07), max_tx_ratio=0.99, deploys=0, configs=0)
- H3 finalized as REFUTED (top_partition=orders_raw_p1 avg_lag=16.7, skew_ratio=1.1x, max_freshness=39.2s)
- H4 finalized as REFUTED (source_api.row_count pct_change=-3.9% (z=-0.37), job_failures=0)
- H5 finalized as SUPPORTED (warehouse_cpu=92.5% (z=13.3), queue_depth=26.5, sibling_dur_z=39.24)

| ID | Category | Target | Status | For | Against |
|---|---|---|---|---|---|
| `H1` | `schema_drift` | `source_api` | **REFUTED** | `[]` | `['E3', 'E10']` |
| `H2` | `code_deploy_config` | `transform_orders` | **REFUTED** | `[]` | `['E2', 'E4', 'E11']` |
| `H3` | `kafka_skew` | `orders_raw` | **REFUTED** | `[]` | `['E8', 'E13']` |
| `H4` | `upstream_data` | `source_api` | **REFUTED** | `[]` | `['E9']` |
| `H5` | `infra_resource` | `warehouse` | **SUPPORTED** | `['E2', 'E5', 'E6', 'E7', 'E19']` | `[]` |

## 3. Tool Calls & Evidence Results
| Step | Evidence ID | Tool | Arguments | Duration (ms) | Result Summary |
|---|---|---|---|---|---|
| 1 | `E1` | `get_lineage` | `{"node":"mart_revenue_daily","direction":"both","depth":7}` | 0.846 | Lineage for mart_revenue_daily (both, depth=7): upstream=['build_revenue_mart', 'fct_orders', 'warehouse', 'transform_orders', 'stg_orders', 'ingest_orders', 'orders_raw', 'source_api'], downstream=[]. |
| 2 | `E2` | `list_changes` | `{"start":"2026-12-17T08:10:00Z","end":"2026-12-18T11:00:00Z"}` | 0.652 | Found 3 change_events in [2026-12-17T08:10:00Z, 2026-12-18T11:00:00Z]. |
| 3 | `E3` | `get_schema_history` | `{"table":"*","start":"2026-12-17T08:10:00Z","end":"2026-12-18T11:00:00Z"}` | 0.466 | Found 0 schema_history events for table='*' in [2026-12-17T08:10:00Z, 2026-12-18T11:00:00Z]. |
| 4 | `E4` | `get_job_runs` | `{"job":"*","start":"2026-12-18T07:25:00Z","end":"2026-12-18T11:00:00Z"}` | 1.583 | Found 70 job_runs for job='*' (0 failures) in [2026-12-18T07:25:00Z, 2026-12-18T11:00:00Z]. |
| 5 | `E5` | `compare_to_baseline` | `{"component":"warehouse","metric":"warehouse_cpu_pct","window":"180m"}` | 31.584 | warehouse.warehouse_cpu_pct over last 180m: current_mean=92.4856 vs baseline_median=45.0643 (z=13.3, +105.5%). |
| 6 | `E6` | `compare_to_baseline` | `{"component":"warehouse","metric":"query_queue_depth","window":"180m"}` | 35.37 | warehouse.query_queue_depth over last 180m: current_mean=26.4862 vs baseline_median=2.0 (z=16.52, +1044.8%). |
| 7 | `E7` | `compare_to_baseline` | `{"component":"sync_inventory","metric":"job_duration_sec","window":"180m"}` | 32.648 | sync_inventory.job_duration_sec over last 180m: current_mean=114.2682 vs baseline_median=33.3045 (z=39.24, +242.9%). |
| 8 | `E8` | `run_select` | `{"sql":"SELECT component, ROUND(AVG(value), 2) AS avg_lag, ROUND(MAX(value), 2) AS max_lag FROM metrics_timeseries WHERE metric = 'kafka_partition_lag' AND component LIKE 'orders_raw_p%' AND ts >= '2026-12-18T08:10:00Z' GROUP BY component ORDER BY avg_lag DESC"}` | 77.023 | Executed validated SELECT returning 4 rows (cols=['component', 'avg_lag', 'max_lag']). |
| 9 | `E9` | `compare_to_baseline` | `{"component":"source_api","metric":"row_count","window":"180m"}` | 35.19 | source_api.row_count over last 180m: current_mean=1258.2105 vs baseline_median=1316.4256 (z=-0.37, -3.9%). |
| 10 | `E10` | `compare_to_baseline` | `{"component":"stg_orders","metric":"null_rate_customer_id","window":"180m"}` | 37.275 | stg_orders.null_rate_customer_id over last 180m: current_mean=0.004 vs baseline_median=0.004 (z=-0.01, +0.9%). |
| 11 | `E11` | `compare_to_baseline` | `{"component":"fct_orders","metric":"duplicate_rate","window":"180m"}` | 44.756 | fct_orders.duplicate_rate over last 180m: current_mean=0.0021 vs baseline_median=0.002 (z=0.07, +2.9%). |
| 12 | `E12` | `compare_to_baseline` | `{"component":"mart_revenue_daily","metric":"revenue_usd","window":"180m"}` | 43.015 | mart_revenue_daily.revenue_usd over last 180m: current_mean=59948.6115 vs baseline_median=62746.0767 (z=-0.37, -4.2%). |
| 13 | `E13` | `compare_to_baseline` | `{"component":"orders_raw","metric":"freshness_lag_sec","window":"180m"}` | 31.542 | orders_raw.freshness_lag_sec over last 180m: current_mean=30.1457 vs baseline_median=30.7295 (z=-0.2, -1.6%). |
| 14 | `E14` | `search_logs` | `{"component":"source_api","query":"","start":"2026-12-18T07:55:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.118 | Found 0 log entries for component='source_api' (query='', level=ANY). |
| 15 | `E15` | `search_logs` | `{"component":"orders_raw","query":"","start":"2026-12-18T07:55:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.036 | Found 0 log entries for component='orders_raw' (query='', level=ANY). |
| 16 | `E16` | `search_logs` | `{"component":"stg_orders","query":"","start":"2026-12-18T07:55:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.215 | Found 0 log entries for component='stg_orders' (query='', level=ANY). |
| 17 | `E17` | `search_logs` | `{"component":"transform_orders","query":"","start":"2026-12-18T07:55:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.218 | Found 8 log entries for component='transform_orders' (query='', level=ANY). |
| 18 | `E18` | `search_logs` | `{"component":"fct_orders","query":"","start":"2026-12-18T07:55:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 0.817 | Found 0 log entries for component='fct_orders' (query='', level=ANY). |
| 19 | `E19` | `search_logs` | `{"component":"warehouse","query":"","start":"2026-12-18T07:55:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.372 | Found 5 log entries for component='warehouse' (query='', level=ANY). |
| 20 | `E20` | `search_logs` | `{"component":"ingest_orders","query":"","start":"2026-12-18T07:55:00Z","end":"2026-12-18T11:00:00Z","limit":15}` | 1.54 | Found 3 log entries for component='ingest_orders' (query='', level=ANY). |

## 4. Final Diagnosis & Stage D Recommendations
- **Summary:** Shared warehouse resource contention (CPU ~96%, high queue depth) slowed jobs across both orders and unrelated sibling pipelines ([E19], [E2], [E5], [E6], [E7]).
- **Root Cause:** Ad-hoc query storm saturated shared warehouse compute, spiking CPU and query queue depth and degrading job_duration_sec across unrelated jobs ([E5], [E6], [E7], [E19]).
- **Where:** `warehouse` (`warehouse -> build_revenue_mart -> mart_revenue_daily`)
- **Why:** At 2026-12-18T08:08:00Z, heavy ad-hoc queries queued on the shared warehouse ([E2], [E19]), driving CPU to ~96% and queue depth >25 ([E5], [E6]), slowing orders jobs and unrelated sibling sync_inventory alike ([E7], [E4]).
- **Confidence Rationale:** Rubric=1.00 (sources=0.35 [3 modalities], temporal=0.25, refuted=0.20 [4/4], mechanism=0.20; penalties: contradictions=-0.00, single_source=-0.00, competing_unrefuted=-0.00) -> 1.00 (High).
- **Proposed Actions:** 2 ranked advisory action(s) (0 executed)
