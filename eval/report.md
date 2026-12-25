# PulseRCA Evaluation Report

- **Offline Passed:** 6/6
- **LLM Mode Status:** Not run (no ANTHROPIC_API_KEY configured)

## Offline vs. LLM Mode Comparison (Measured Results)

| ID | Scenario | Mode | Cat OK | Comp OK | Onset Δ (m) | EvRel | Calls | Confidence | Tokens | Cost (USD) | Runtime (s) | Pass |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Upstream Schema Drift | `offline` | PASS | PASS | 3.0 | 1.00 | 20 | 1.00 (High) | 0 | $0.0000 | 2.01 | **PASS** |
| 1 | Upstream Schema Drift | `llm` | not run | not run | not run | not run | not run | not run | not run | not run | not run | *not run (no key)* |
| 2 | Bad Deploy Join Fan-Out | `offline` | PASS | PASS | 4.0 | 1.00 | 20 | 1.00 (High) | 0 | $0.0000 | 2.03 | **PASS** |
| 2 | Bad Deploy Join Fan-Out | `llm` | not run | not run | not run | not run | not run | not run | not run | not run | not run | *not run (no key)* |
| 3 | Kafka Partition Skew | `offline` | PASS | PASS | 0.0 | 0.95 | 20 | 0.89 (High) | 0 | $0.0000 | 2.01 | **PASS** |
| 3 | Kafka Partition Skew | `llm` | not run | not run | not run | not run | not run | not run | not run | not run | not run | *not run (no key)* |
| 4 | Upstream Source Outage | `offline` | PASS | PASS | 0.0 | 1.00 | 20 | 1.00 (High) | 0 | $0.0000 | 1.94 | **PASS** |
| 4 | Upstream Source Outage | `llm` | not run | not run | not run | not run | not run | not run | not run | not run | not run | *not run (no key)* |
| 5 | Warehouse Resource Contention | `offline` | PASS | PASS | 2.0 | 1.00 | 20 | 1.00 (High) | 0 | $0.0000 | 1.94 | **PASS** |
| 5 | Warehouse Resource Contention | `llm` | not run | not run | not run | not run | not run | not run | not run | not run | not run | *not run (no key)* |
| 6 | Ambiguous Overlapping Signals | `offline` | PASS | PASS | 1.0 | 1.00 | 20 | 0.32 (Low) | 0 | $0.0000 | 1.94 | **PASS** |
| 6 | Ambiguous Overlapping Signals | `llm` | not run | not run | not run | not run | not run | not run | not run | not run | not run | *not run (no key)* |

## 20-Seed Unseen Incident Robustness & Healthy Negative Control

- **Random Seeds Evaluated:** `20`
- **Category Accuracy:** `100.0%`
- **Component Accuracy:** `100.0%`
- **Mean Onset Error:** `1.10 min`
- **Healthy-Window Negative Control:** `0/5` false positives (`FPR=0.0%`)

### Confidence Calibration / Reliability Table

| Confidence Bucket | Count | Mean Confidence | Observed Category Accuracy |
|---|---|---|---|
| High (>=0.75) | 15 | 0.97 | 100.0% |
| Medium (0.55-0.74) | 2 | 0.60 | 100.0% |
| Low (<0.55) | 3 | 0.32 | 100.0% |
