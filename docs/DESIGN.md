# PulseRCA System Design

## 1. Problem Statement

Modern data platforms span API ingestion, event streams (Kafka), warehouse transformations, and downstream revenue/BI marts. When a metric breaks—such as a sudden revenue drop, duplicate inflation, or freshness SLA breach—on-call engineers must correlate telemetry across metrics, logs, schema history, job runs, and deployment events to determine **what** broke, **where** in the lineage graph it originated, and **why** it propagated.

Giving an autonomous agent write access to production databases or orchestrators introduces unacceptable operational risk. **PulseRCA** provides a strictly **read-only**, 3-stage agentic RCA pipeline that isolates root causes, quantifies confidence with a deterministic rubric, cites immutable evidence IDs, and generates human-reviewed remediation proposals without ever executing writes.

---

## 2. Architecture (Observe/Detect → Investigate → Diagnose)

```mermaid
flowchart TB
    subgraph Target["Live Data Platform (Read-Only Surface)"]
        DB[("SQLite Telemetry & Metadata<br/>URI: file:...?mode=ro + PRAGMA query_only=ON")]
        LOGS[("Component JSONL Logs<br/>Opened with mode='r' only")]
    end

    subgraph StageA["Stage A — Observe & Detect (agent/detector.py)"]
        DET["Seasonality-Aware Rolling Median + MAD<br/>EWMA Z-Score + Hard SLA Rules"]
        SIG["Signal Objects (metric, component, onset, deviation)"]
        INC["Deduplicated Incident"]
        DET --> SIG --> INC
    end

    subgraph Gateway["Single Read-Only Gateway (tools/gateway.py)"]
        ALLOW["8-Tool Allowlist<br/>(query_metrics, compare_to_baseline, search_logs,<br/>get_lineage, list_changes, get_schema_history,<br/>get_job_runs, run_select)"]
        SQLV["sqlglot AST Validator<br/>(Single SELECT, No Comments, LIMIT <= 500, Timeout)"]
        AUD[("Append-Only Audit Log<br/>audit/audit.jsonl")]
        ALLOW --- SQLV
        ALLOW --> AUD
    end

    subgraph StageB["Stage B — Investigate (agent/investigator.py)"]
        HB["Structured Hypothesis Board<br/>(>=3 hypotheses across categories;<br/>evidence_for / evidence_against / status)"]
        LOOP["Claude Tool-Use Loop (ANTHROPIC_MODEL)<br/>or Deterministic Offline Rule Engine"]
        HB <--> LOOP
    end

    subgraph StageC["Stage C — Diagnose & Report (agent/diagnoser.py)"]
        RUB["Transparent Confidence Rubric<br/>(agent/confidence.py)"]
        CIT["Citation Enforcer<br/>(Every claim must cite [E#])"]
        OUT["Validated Diagnosis<br/>reports/<id>.{md,json} + Approval Packages"]
        RUB --> CIT --> OUT
    end

    DB --> DET
    DB --> ALLOW
    LOGS --> ALLOW
    INC --> LOOP
    LOOP <-->|"Returns EvidenceRecord [E1..En]"| ALLOW
    LOOP --> RUB
```

### Stage Responsibilities
- **Stage A (`pulserca/agent/detector.py`)**: Purely statistical and rule-based (zero LLM calls). Computes per-hour-of-day median and MAD over a 7-day 1-minute baseline, smooths observation z-scores with EWMA (`alpha=0.25`), applies hard SLA rules (`freshness_lag_sec > 600`, `job_failure >= 1`, `null_rate > 0.10`, `duplicate_rate > 0.05`), and groups correlated `Signal`s into a single `Incident`.
- **Stage B (`pulserca/agent/investigator.py`)**: Executes within a bounded step budget (`PULSERCA_MAX_STEPS`). Uses Claude's tool-use loop when `ANTHROPIC_API_KEY` is present, or `investigate_deterministic` when offline. Walks lineage upstream, correlates `change_events` and `schema_history` within a lookback window, inspects sibling components (`sync_inventory`, `orders_raw_p0..p3`, `warehouse`) to localize scope, and records both confirming and disconfirming evidence.
- **Stage C (`pulserca/agent/diagnoser.py` & `pulserca/agent/confidence.py`)**: Produces a validated Pydantic `Diagnosis`, enforces `[E#]` citation coverage on `summary`, `root_cause`, and `why`, computes blast radius and lineage path, and renders Markdown/JSON reports.

---

## 3. Read-Only Enforcement

Read-only execution is enforced at four independent layers and verified by [tests/test_readonly.py](file:///c:/Users/DHANUSHKUMAR/OneDrive/Desktop/diagnosis/tests/test_readonly.py):

1. **Read-Only SQLite URI & Pragma:**
   - Every connection in `ReadOnlyGateway` and `detector.py` opens SQLite with `sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)` followed by `PRAGMA query_only = ON;`. Direct `.execute("INSERT ...")` or `CREATE TABLE` calls raise `sqlite3.OperationalError`.
   - Component logs (`data/logs/*.jsonl`) are opened strictly in `"r"` text mode.
2. **AST-Level SQL Validator (`pulserca/tools/sql_validator.py`):**
   - `validate_and_limit_sql` tokenizes and parses SQL with `sqlglot` (`read="sqlite"`).
   - Rejects empty SQL, raw/AST comments (`--`, `/* */`), multiple/stacked statements, non-`Select` root expressions, `INTO`, forbidden functions (`load_extension`, `fts3_tokenizer`, `writefile`, `edit`), and all mutating/DDL/pragma AST nodes (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `CREATE`, `ALTER`, `ATTACH`, `PRAGMA`, etc.).
   - Caps or injects `LIMIT` (`default=200`, `max=500`) and executes with a `set_progress_handler` deadline timeout (`2.0s`).
3. **Single Tool Gateway Allowlist (`pulserca/tools/gateway.py`):**
   - `ALLOWED_TOOLS` permits only 8 read-only tools: `query_metrics`, `compare_to_baseline`, `search_logs`, `get_lineage`, `list_changes`, `get_schema_history`, `get_job_runs`, and `run_select`.
   - Calling any unlisted tool raises `ToolNotAllowedError` and writes a `"status": "blocked"` audit record.
4. **Append-Only Audit Log (`audit/audit.jsonl`):**
   - Every tool invocation logs `timestamp`, `tool`, `args`, `evidence_id`, `result_hash` (SHA-256 prefix), `duration_ms`, `status`, `read_only: true`, and `writes_performed: 0`.
   - End-to-end tests assert DB SHA-256 checksums are identical before and after full runs.

---

## 4. Hypothesis Board

Stage B maintains a structured `Hypothesis` list (`pulserca/models.py`):
- **Fields:** `id` (`H1..H5`), `category` (`schema_drift`, `code_deploy_config`, `kafka_skew`, `upstream_data`, `infra_resource`), `statement`, `target_component`, `evidence_for` (`[E#]`), `evidence_against` (`[E#]`), `status` (`open | supported | refuted`), and `confidence_notes`.
- **Lifecycle:**
  1. At initialization, at least 3–5 competing hypotheses spanning distinct fault categories are created in `open` state.
  2. As read-only tool calls return `EvidenceRecord`s (`E1..En`), supporting and disconfirming evidence IDs are attached to each hypothesis.
  3. Unsupported hypotheses contradicted by metric/log/sibling checks transition to `refuted` (forming `hypotheses_ruled_out` in Stage C).
  4. When signals are weak or overlapping without decisive multi-modal confirmation (e.g., Scenario 6), multiple plausible hypotheses remain `open`, triggering the rubric's unrefuted-alternative cap and `Low` confidence output.

---

## 5. Confidence Rubric (`pulserca/agent/confidence.py`)

Confidence is computed deterministically by `compute_confidence(...)` rather than trusting LLM self-report:

| Dimension | Score Rule | Max Impact |
|---|---|---|
| Independent Modalities | 3+ modalities (`metrics`, `logs`, `changes/schema`, `job_runs`) = `+0.35`; 2 = `+0.24`; 1 = `+0.10` | `+0.35` |
| Temporal Alignment | Cause precedes effect within onset window = `+0.25`; otherwise `+0.05` | `+0.25` |
| Alternatives Refuted | `0.20 * (refuted_count / max(1, total_hypotheses - 1))` | `+0.20` |
| Mechanism Explained | Causal chain verified end-to-end = `+0.20`; otherwise `+0.05` | `+0.20` |
| Contradiction Penalty | `-0.10` per unexplained contradicting evidence item | `-0.30` |
| Single-Source Penalty | `-0.20` if `<= 1` independent modality supports the diagnosis | `-0.20` |
| Competing Unrefuted Penalty | `-0.14` per `open` or extra `supported` hypothesis | `-0.35` |

- **Unrefuted Alternative Cap:** If any competing hypothesis remains unrefuted (`open` or `>1 supported`), score is capped at **`<= 0.60`**.
- **LLM Lower-Bound Rule:** `final_confidence = min(rubric_score, llm_confidence)` when `llm_confidence` is provided—an LLM can reduce confidence, never inflate it.
- **Thresholds:** `High` (`>= 0.75`), `Medium` (`0.55–0.74`), `Low` (`< 0.55`).

---

## 6. Evaluation Results (`eval/report.md`)

Evaluated across all 6 seeded scenarios (`6/6 passed`):

| ID | Scenario | Expected Category | Predicted Category | Cat OK | Component OK | Onset Δ (min) | Evidence Rel | Tool Calls | Confidence | Calibration OK | Pass |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Upstream Schema Drift | `schema_drift` | `schema_drift` | PASS | PASS | 3.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 2 | Bad Deploy Join Fan-Out | `code_deploy_config` | `code_deploy_config` | PASS | PASS | 4.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 3 | Kafka Partition Skew | `kafka_skew` | `kafka_skew` | PASS | PASS | 0.0 | 0.95 | 20 | 0.89 (High) | PASS | **PASS** |
| 4 | Upstream Source Outage | `upstream_data` | `upstream_data` | PASS | PASS | 0.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 5 | Warehouse Resource Contention | `infra_resource` | `infra_resource` | PASS | PASS | 2.0 | 1.00 | 20 | 1.00 (High) | PASS | **PASS** |
| 6 | Ambiguous Overlapping Signals | `ambiguous` | `ambiguous` | PASS | PASS | 1.0 | 1.00 | 20 | 0.32 (Low) | PASS | **PASS** |

---

## 7. Limitations & Future Work

- **Simulated Telemetry vs. Production Irregularity:** The simulator emits uniform 1-minute buckets into SQLite and JSONL files; real production stacks exhibit delayed scraping, clock skew, and partial telemetry gaps.
- **Single-Incident Grouping Window:** Stage A currently groups active anomalies into one `Incident`; concurrent unrelated outages would benefit from connected-component clustering over the lineage graph.
- **Read-Only Production Adapters:** Future work replaces the SQLite/JSONL backend behind `ReadOnlyGateway` with credential-scoped read-only adapters for Prometheus/Datadog, Airflow/dbt Cloud metadata APIs, Kafka AdminClient consumer offset inspection, and Snowflake/BigQuery `INFORMATION_SCHEMA` & `QUERY_HISTORY`.
- **Automated Human-in-the-Loop Approval:** Change approval packages (`docs/approval_packages/INC-Sx.md`) can integrate with Slack/PagerDuty/Jira webhooks so an on-call engineer explicitly signs off before any external runbook executes.
