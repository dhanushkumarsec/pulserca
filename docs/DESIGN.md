# PulseRCA System Design (Level 1 + Level 2)

## 1. Problem Statement

Data platforms span ingestion APIs, Kafka topics, warehouse SQL transformations, and executive marts. When metrics break (schema drift, join fan-out, hot Kafka partitions, external outages, or shared compute saturation), engineers need rapid, trustworthy root-cause diagnosis and safe remediation planning—without risking automated writes or prompt-injection hijacking.

**PulseRCA** implements a strictly **read-only** 4-stage pipeline (**Observe/Detect -> Investigate -> Diagnose -> Recommend**) terminating at an explicit **Human Approval Gate** that emits a change-management handoff ticket only after human sign-off.

---

## 2. End-to-End Architecture

```mermaid
flowchart TB
    subgraph Platform["Simulated Data Platform (Read-Only Surface)"]
        DB[("SQLite DB<br/>file:...?mode=ro + query_only=ON")]
        LOGS[("JSONL Logs<br/>open mode='r'")]
    end

    subgraph StageA["Stage A: Observe & Detect (agent/detector.py)"]
        DET["Seasonality Median + MAD + EWMA Z-Score + SLA Rules"]
        INC["Deduplicated Incident (Signals[])"]
        DET --> INC
    end

    subgraph Gateway["Single Read-Only Gateway (tools/gateway.py)"]
        ALLOW["8-Tool Allowlist + Evidence E1..En"]
        SQLV["sqlglot AST Validator (Single SELECT, LIMIT<=500, 2s Timeout)"]
        AUD[("SHA-256 Hash-Chained audit/audit.jsonl")]
        ALLOW --- SQLV
        ALLOW --> AUD
    end

    subgraph StageB["Stage B: Investigate (agent/investigator.py)"]
        HB["Hypothesis Board (>=3 categories, for/against, status)"]
        INV["Claude Tool-Use Loop (Budgets) / Offline Deterministic Fallback"]
        SEC["Untrusted Data Framing & Injection Scanner"]
        HB <--> INV --- SEC
    end

    subgraph StageC["Stage C: Diagnose (agent/diagnoser.py + confidence.py)"]
        CONF["Transparent Confidence Rubric + Unrefuted Cap (<=0.60)"]
        CIT["Strict [E#] Citation Validator"]
        CONF --> CIT
    end

    subgraph StageD["Stage D: Recommend (agent/recommender.py)"]
        CAT["Fixed 10-Action Catalog + Read-Only Preconditions + Baseline Validation + Rollback"]
    end

    subgraph Gate["Human Approval Gate (agent/approval_gate.py)"]
        STOP["Stops at AWAITING_APPROVAL"]
        DEC["record_decision() -> approvals/<id>.json"]
        HAND["APPROVED -> handoff/<id>_handoff.md (0 executions)"]
        STOP --> DEC --> HAND
    end

    DB --> DET
    DB --> ALLOW
    LOGS --> ALLOW
    INC --> INV
    INV <-->|"[E#] Evidence Only"| ALLOW
    INV --> CONF
    CIT --> CAT --> STOP
```

---

## 3. Approval Gate State Machine (`pulserca/agent/approval_gate.py`)

```mermaid
stateDiagram-v2
    [*] --> DETECTED
    DETECTED --> INVESTIGATED: Stage B Complete
    INVESTIGATED --> DIAGNOSED: Stage C Complete
    DIAGNOSED --> RECOMMENDED: Stage D Complete
    RECOMMENDED --> AWAITING_APPROVAL: Pipeline Stops Here
    AWAITING_APPROVAL --> APPROVED: record_decision(APPROVED) -> handoff/
    AWAITING_APPROVAL --> REJECTED: record_decision(REJECTED)
    AWAITING_APPROVAL --> NEEDS_MORE_INVESTIGATION: record_decision(...)
    AWAITING_APPROVAL --> EXPIRED: Timeout / Expired
    NEEDS_MORE_INVESTIGATION --> INVESTIGATED: Re-run Stage B
    NEEDS_MORE_INVESTIGATION --> EXPIRED
    APPROVED --> [*]
    REJECTED --> [*]
    EXPIRED --> [*]
```

Invalid transitions (e.g., jumping `DETECTED -> APPROVED` or `DIAGNOSED -> APPROVED`) raise `InvalidStateTransitionError`. Even in `APPROVED`, no remediation executor exists—only `handoff/<incident_id>_handoff.md` is generated.

---

## 4. Stage D: Recommender, Fixed Catalog & Grounding (`pulserca/agent/recommender.py`)

- **Fixed 10-Action Catalog (`ACTION_CATALOG`):** `rollback_deploy`, `revert_config_change`, `restore_or_remap_schema`, `rebalance_or_repartition_consumers`, `scale_or_throttle_warehouse_resources`, `escalate_to_upstream_owner_and_backfill`, `deduplicate_and_backfill_downstream`, `pause_downstream_jobs_and_notify`, `monitor_only`, `gather_more_evidence`. Pydantic rejects any action outside this `Literal` enum.
- **Evidence Grounding:**
  - Every `RemediationAction.description` cites `[E#]` IDs collected from `ReadOnlyGateway`.
  - `PreconditionCheck` items verify live read-only status (`pass` / `fail` / `unknown`) via `get_job_runs`, `list_changes`, `get_schema_history`, and `compare_to_baseline` before proposing actions.
  - `ValidationApproach.success_threshold` embeds measured baseline values from `compare_to_baseline` rather than arbitrary constants.
  - `RemediationAction.confidence` is strictly bounded (`<= diagnosis.confidence`).
- **Low-Confidence Safeguard:** When `diagnosis.confidence_label == "Low"` or `category == "ambiguous"`, Stage D permits **only** `gather_more_evidence` and `monitor_only`, recording `no_corrective_action_reason`.

---

## 5. Read-Only Enforcement & Security Architecture

Full threat analysis, attack vectors, and test mappings live in [docs/THREAT_MODEL.md](THREAT_MODEL.md). Key invariants:
1. SQLite URI `file:...?mode=ro` + `PRAGMA query_only=ON`; logs opened `"r"` only.
2. `sqlglot` AST validator rejects comments, multi-statements, and all non-`Select` ASTs; enforces `LIMIT <= 500` and 2s timeout.
3. Single 8-tool gateway allowlist (`ReadOnlyGateway`) + static AST verification (`test_least_privilege_static_proof`) ensuring zero `execute*`/`apply*`/`write*` functions exist in `pulserca/agent/`.
4. SHA-256 hash-chained `audit/audit.jsonl` verified via `python -m pulserca.verify_audit <file>`.
5. Untrusted-data `<UNTRUSTED_PLATFORM_DATA>` wrapping and injection directive filtering in `investigator.py`.

---

## 6. Confidence Rubric & Hypothesis Board

- **Hypothesis Board (`Hypothesis`):** Initializes competing hypotheses across `schema_drift`, `code_deploy_config`, `kafka_skew`, `upstream_data`, and `infra_resource`; attaches `evidence_for` and `evidence_against` `[E#]` IDs; transitions each to `supported`, `refuted`, or `open`.
- **Confidence Rubric (`compute_confidence`):**
  - Positive points: independent modalities (up to `+0.35`), temporal alignment (`+0.25`), alternatives refuted (up to `+0.20`), mechanism explained (`+0.20`).
  - Penalties: contradicting evidence (`-0.10` each), single-source (`-0.20`), competing unrefuted (`-0.14` each).
  - **Cap:** `<= 0.60` if any competing hypothesis remains unrefuted; LLM confidence can only lower, never raise, the rubric score.

---

## 7. Measured Evaluation Results (`eval/report.md`)

- **6 Fixed Scenarios (Offline):** `6/6` passed (`S1=1.00 High`, `S2=1.00 High`, `S3=0.89 High`, `S4=1.00 High`, `S5=1.00 High`, `S6=0.32 Low`).
- **20-Seed Unseen Custom Incidents:** `100.0%` category accuracy, `100.0%` component accuracy, `1.10 min` mean onset error, `0/5` healthy false positives (`0.0%` FPR).
- **Calibration Table:** `High (>=0.75)` (15 cases, mean `0.97`, acc `100.0%`); `Medium (0.55-0.74)` (2 cases, mean `0.60`, acc `100.0%`); `Low (<0.55)` (3 cases, mean `0.32`, acc `100.0%`).

---

## 8. Limitations & Future Work

- Simulated 1-minute SQLite/JSONL telemetry vs. noisy multi-tenant production telemetry.
- Live Anthropic API runs require an external `ANTHROPIC_API_KEY` (mocked tests verify the full loop offline).
- Future adapters: Prometheus/Datadog, Airflow/dbt Cloud `Viewer` APIs, Kafka AdminClient, and Snowflake/BigQuery read-only metadata views.
