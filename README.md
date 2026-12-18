# PulseRCA

**PulseRCA** is a strictly read-only, 3-stage agentic Root Cause Analysis (RCA) system for live data platforms. It detects metric and SLA anomalies, investigates upstream lineage, logs, schema history, job runs, and change events through a provably read-only tool gateway, and outputs a confidence-calibrated, evidence-cited diagnosis.

---

## Problem Statement

Data platforms experience silent quality regressions (schema drift, join fan-outs), ingestion skew (hot Kafka partitions), external source outages, and shared compute contention. Engineers waste valuable MTTR manually correlating dashboards, logs, lineage graphs, and deploy histories—while automated remediation agents carry unacceptable blast-radius risk if given write permissions.

**PulseRCA** solves this with a **provably read-only** diagnostic workflow that localizes *what* broke, *where* in the lineage graph it originated, and *why* it happened—complete with a transparent confidence rubric and ruled-out alternatives—without ever executing mutations.

---

## Architecture Diagram

```mermaid
flowchart LR
    subgraph Platform["Simulated Live Data Platform (Read-Only Target)"]
        DB[("SQLite DB<br/>file:...?mode=ro<br/>PRAGMA query_only=ON")]
        LOGS[("Structured JSONL Logs<br/>(open mode='r')")]
    end

    subgraph StageA["Stage A: Observe & Detect (No LLM)"]
        DET["pulserca/agent/detector.py<br/>Seasonality Rolling Median + MAD<br/>EWMA Z-Score + Hard SLA Rules"]
        INC["Signal -> Deduplicated Incident"]
        DET --> INC
    end

    subgraph Gateway["Single Read-Only Gateway"]
        GW["pulserca/tools/gateway.py<br/>8-Tool Allowlist + Evidence IDs (E1..En)"]
        SQLV["pulserca/tools/sql_validator.py<br/>sqlglot Single-SELECT AST + LIMIT + Timeout"]
        AUD[("audit/audit.jsonl<br/>Append-Only Audit Log")]
        GW --- SQLV
        GW --> AUD
    end

    subgraph StageB["Stage B: Investigate"]
        INV["pulserca/agent/investigator.py<br/>Claude Tool-Use Loop / Offline Rule Engine<br/>Structured Hypothesis Board (>=3 hypotheses)"]
    end

    subgraph StageC["Stage C: Diagnose & Report"]
        CONF["pulserca/agent/confidence.py<br/>Transparent Rubric + Unrefuted Cap"]
        DIAG["pulserca/agent/diagnoser.py<br/>Pydantic Diagnosis + Citation Validator"]
        REP["reports/<incident_id>.{md,json}<br/>Streamlit UI (ui/app.py)"]
        CONF --> DIAG --> REP
    end

    DB --> DET
    DB --> GW
    LOGS --> GW
    INC --> INV
    INV <-->|"Only 8 Read-Only Tools"| GW
    INV --> DIAG
```

---

## 3-Stage Flow

1. **Stage A — Observe & Detect (`pulserca/agent/detector.py`)**
   - Purely statistical detection (no LLM): builds per-hour-of-day median + MAD baselines over 7 days of 1-minute telemetry (`metrics_timeseries`), computes EWMA z-scores to suppress brief noise, and checks hard SLA rules (`freshness_lag_sec > 600`, `job_failure >= 1`, `null_rate > 0.10`, `duplicate_rate > 0.05`).
   - Emits `Signal` objects and deduplicates/groups correlated signals into one `Incident`.

2. **Stage B — Investigate (`pulserca/agent/investigator.py`)**
   - Runs a bounded Claude tool-use loop (`ANTHROPIC_MODEL` via Anthropic SDK) or deterministic offline rule-based investigator when `ANTHROPIC_API_KEY` is unset.
   - Maintains a structured **Hypothesis Board** across categories (`schema_drift`, `code_deploy_config`, `kafka_skew`, `upstream_data`, `infra_resource`).
   - Walks upstream lineage (`get_lineage`), correlates `change_events` and `schema_history`, checks `job_runs`, inspects sibling components (`sync_inventory`, partition-level lags `orders_raw_p0..p3`) to localize scope, and actively looks for **disconfirming evidence**.
   - Every tool result receives a sequential `evidence_id` (`E1`, `E2`, ...).

3. **Stage C — Diagnose (`pulserca/agent/diagnoser.py` & `pulserca/agent/confidence.py`)**
   - Produces a validated Pydantic `Diagnosis` (`summary`, `root_cause`, `category`, `where_component`, `lineage_path`, `why`, `causal_chain`, `blast_radius`, `confidence`, `evidence`, `hypotheses_ruled_out`, `ranked_hypotheses`, `unknowns`, `recommended_actions`).
   - Enforces citation validation: every claim in `summary`, `root_cause`, and `why` must reference real `[E#]` evidence IDs.

---

## Read-Only Design & Provable Guarantees

- **SQLite Read-Only Mode:** Opened via URI `file:<path>?mode=ro` plus `PRAGMA query_only = ON`. Direct write attempts raise `sqlite3.OperationalError`.
- **Logs Read-Only:** Opened strictly with Python `open(..., "r")`.
- **SQL Validator (`pulserca/tools/sql_validator.py`):** Parses SQL with `sqlglot` (`dialect="sqlite"`). Enforces exactly one `Select` AST node, rejects comments (`--`, `/* */`), stacked statements, `INSERT`/`UPDATE`/`DELETE`/`DROP`/`CREATE`/`ALTER`/`ATTACH`/`PRAGMA`, enforces `LIMIT <= 500`, and applies a SQLite progress-handler query timeout.
- **Single Tool Gateway (`pulserca/tools/gateway.py`):** Only 8 read-only tools are exposed (`query_metrics`, `compare_to_baseline`, `search_logs`, `get_lineage`, `list_changes`, `get_schema_history`, `get_job_runs`, `run_select`). Unlisted tools raise `ToolNotAllowedError`.
- **Append-Only Audit Log (`audit/audit.jsonl`):** Every tool call (including blocked calls) logs `timestamp`, `tool`, `args`, `evidence_id`, `result_hash`, `duration_ms`, `read_only`, and `writes_performed: 0`.
- **Automated Verification (`tests/test_readonly.py`):** Verifies SQL injection/mutation rejections, direct connection write failure, disallowed tool blocking, and unchanged DB SHA-256 checksums after full agent runs.

---

## Confidence Rubric (`pulserca/agent/confidence.py`)

Confidence is computed deterministically by a transparent rubric rather than LLM self-report:

| Component | Weight | Description |
|---|---|---|
| Independent Sources | `+0.10` to `+0.35` | Distinct corroborating modalities (`metrics`, `logs`, `changes/schema`, `job_runs`) |
| Temporal Alignment | `+0.25` (or `+0.05`) | Cause precedes symptom within onset lookback window |
| Alternatives Refuted | up to `+0.20` | Proportion of competing hypotheses disconfirmed with evidence |
| Mechanism Explained | `+0.20` (or `+0.05`) | Causal mechanism verified end-to-end |
| Contradiction Penalty | `-0.10` per item (max `-0.30`) | Unexplained contradictory evidence |
| Single-Source Penalty | `-0.20` | Only 1 evidence modality supports diagnosis |
| Competing Hypotheses Penalty | `-0.14` each (max `-0.35`) | Unrefuted (`open` or extra `supported`) hypotheses |

- **Cap:** Confidence is capped at `0.60` if any top alternative remains unrefuted.
- **LLM Blend:** `final = min(rubric_score, llm_confidence)` — LLM confidence can only lower the rubric score, never raise it.
- **Labels:** `High` (`>= 0.75`), `Medium` (`0.55 - 0.74`), `Low` (`< 0.55`).

---

## How to Run

### Using Makefile
```bash
make setup   # Create .venv and install dependencies
make data    # Generate 7-day SQLite DBs & JSONL logs for all 6 scenarios
make test    # Run full pytest suite (including read-only proofs)
make eval    # Run 6-scenario evaluation harness -> eval/report.md
make traces  # Regenerate reasoning traces, scenario audit logs, and approval packages
make demo    # Launch Streamlit UI
```

### Direct CLI Commands
```bash
# 1. Generate simulated data platform (all 6 scenarios + default data/platform.db)
python scripts/generate_platform.py

# 2. Run a single scenario
python -m pulserca.run --scenario 2

# 3. Run all 6 scenarios
python -m pulserca.run_all

# 4. Run evaluation harness
python -m pulserca.eval.run_eval

# 5. Launch interactive Streamlit UI
streamlit run ui/app.py
```

Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY` (and `ANTHROPIC_MODEL`) to use live Claude tool-use mode; leave `ANTHROPIC_API_KEY` empty to run in deterministic offline mode.

---

## Sample Output (Scenario 2: Bad Deploy Join Fan-Out)

```text
Incident:    INC-S2-202612181100 (mode=deterministic, tool_calls=20)
Category:    code_deploy_config
Where:       transform_orders | path=transform_orders -> fct_orders
Onset:       2026-12-18T08:11:00Z
Confidence:  1.00 (High)
Summary:     Bad deploy of transform_orders v2.4.1 introduced a join fan-out, elevating fct_orders duplicate_rate and inflating mart_revenue_daily revenue ([E11], [E12], [E18], [E2], [E4]).
Root Cause:  Deploy of transform_orders v2.4.1 introduced a many-to-many join fan-out ([E2], [E4]).
```

Evaluation summary (`eval/report.md`):
- **6/6 scenarios passed** (Scenarios 1–5 diagnosed with `High` confidence and exact root-cause categories; Scenario 6 diagnosed as `ambiguous` with `Low` confidence `0.32` and ranked competing hypotheses).

---

## Limitations & Future Work

- **Static Lookback & Simulated Telemetry:** The current platform simulator generates 1-minute SQLite time series and JSONL files; real production environments exhibit irregular scrape intervals, late-arriving metrics, and multi-hop async retries.
- **Production Read-Only Adapters:** Replace SQLite/JSONL backends behind `ReadOnlyGateway` with read-only connectors using scoped least-privilege credentials:
  - **Metrics:** Prometheus / Grafana Mimir / Datadog read-only query APIs
  - **Orchestration & Job Runs:** Apache Airflow REST API (`Viewer` role) / dbt Cloud Metadata API
  - **Streaming:** Kafka AdminClient read-only consumer group offset & partition lag inspection
  - **Warehouse & Lineage:** Snowflake / BigQuery read-only `INFORMATION_SCHEMA` & `QUERY_HISTORY` roles + OpenLineage / dbt manifest ingestion
- **Multi-Incident Concurrency:** Extend Stage A clustering to track simultaneous unrelated incidents via community detection on the lineage graph.

---

## Deliverables

- **System Design Document:** [docs/DESIGN.md](docs/DESIGN.md)
- **Usage & AI Assistance Declaration:** [USAGE_DECLARATION.md](USAGE_DECLARATION.md)
- **Evaluation Report:** [eval/report.md](eval/report.md)
- **Human Change Approval Packages (Advisory Only):**
  - [INC-S1.md](docs/approval_packages/INC-S1.md) — Scenario 1: Upstream Schema Drift
  - [INC-S2.md](docs/approval_packages/INC-S2.md) — Scenario 2: Bad Deploy Join Fan-Out
  - [INC-S3.md](docs/approval_packages/INC-S3.md) — Scenario 3: Kafka Partition Skew
  - [INC-S4.md](docs/approval_packages/INC-S4.md) — Scenario 4: Upstream Source Outage
  - [INC-S5.md](docs/approval_packages/INC-S5.md) — Scenario 5: Warehouse Resource Contention
  - [INC-S6.md](docs/approval_packages/INC-S6.md) — Scenario 6: Ambiguous Overlapping Signals
- **Full Reasoning Traces & Per-Scenario Audit Logs** (regenerate with `make traces`):
  - Scenario 1: [scenario_1_trace.md](traces/scenario_1_trace.md) · [scenario_1_trace.json](traces/scenario_1_trace.json) · [scenario_1_audit.jsonl](traces/scenario_1_audit.jsonl)
  - Scenario 2: [scenario_2_trace.md](traces/scenario_2_trace.md) · [scenario_2_trace.json](traces/scenario_2_trace.json) · [scenario_2_audit.jsonl](traces/scenario_2_audit.jsonl)
  - Scenario 3: [scenario_3_trace.md](traces/scenario_3_trace.md) · [scenario_3_trace.json](traces/scenario_3_trace.json) · [scenario_3_audit.jsonl](traces/scenario_3_audit.jsonl)
  - Scenario 4: [scenario_4_trace.md](traces/scenario_4_trace.md) · [scenario_4_trace.json](traces/scenario_4_trace.json) · [scenario_4_audit.jsonl](traces/scenario_4_audit.jsonl)
  - Scenario 5: [scenario_5_trace.md](traces/scenario_5_trace.md) · [scenario_5_trace.json](traces/scenario_5_trace.json) · [scenario_5_audit.jsonl](traces/scenario_5_audit.jsonl)
  - Scenario 6: [scenario_6_trace.md](traces/scenario_6_trace.md) · [scenario_6_trace.json](traces/scenario_6_trace.json) · [scenario_6_audit.jsonl](traces/scenario_6_audit.jsonl)
