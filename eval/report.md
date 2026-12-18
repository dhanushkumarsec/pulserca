# PulseRCA Evaluation Report

- **Scenarios Passed:** 6/6
- **Mode:** `deterministic`

| ID | Scenario | Expected Category | Predicted Category | Cat OK | Component OK | Onset Δ (min) | Evidence Rel | Tool Calls | Confidence | Calibration OK | Pass |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Upstream Schema Drift | `schema_drift` | `schema_drift` | PASS | PASS | 3.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 2 | Bad Deploy Join Fan-Out | `code_deploy_config` | `code_deploy_config` | PASS | PASS | 4.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 3 | Kafka Partition Skew | `kafka_skew` | `kafka_skew` | PASS | PASS | 0.0 | 0.95 | 20 | 0.89 (High) | PASS | **PASS** |
| 4 | Upstream Source Outage | `upstream_data` | `upstream_data` | PASS | PASS | 0.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 5 | Warehouse Resource Contention | `infra_resource` | `infra_resource` | PASS | PASS | 2.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 6 | Ambiguous Overlapping Signals | `ambiguous` | `ambiguous` | PASS | PASS | 1.0 | 1.00 | 20 | 0.32 (Low) | PASS | **PASS** |
