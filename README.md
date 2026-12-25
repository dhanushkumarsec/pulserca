# PulseRCA

**PulseRCA** is a strictly **read-only** agentic Root Cause Analysis (Level 1) and Advisory Remediation & Change-Approval system (Level 2) for data platforms. It detects statistical & SLA anomalies, investigates root causes across lineage, metrics, logs, job runs, and change events, calibrates confidence via a deterministic rubric, proposes evidence-grounded remediation plans from a fixed catalog, and stops at a human approval gate—never executing mutations.

---

## Problem Statement

Modern data platforms fail across ingestion APIs, Kafka partitions, warehouse joins, and shared compute pools. On-call engineers spend high MTTR stitching together dashboards, logs, and deploy histories, while autonomous remediation agents pose unacceptable blast-radius risks if granted write permissions or manipulated by prompt injections in untrusted telemetry.

**PulseRCA** delivers end-to-end diagnosis and change-management preparation (**What, Where, Why, Confidence, Ranked Actions, Preconditions, Validation, Rollback**) while proving **0 platform writes** through architectural read-only isolation, hash-chained audit logs, and an explicit human approval gate.

---

## Architecture

```mermaid
flowchart LR
    subgraph Platform["Simulated Live Data Platform (Read-Only Target)"]
        DB[("SQLite DB<br/>URI: file:...?mode=ro<br/>PRAGMA query_only=ON")]
        LOGS[("JSONL Logs<br/>open(..., 'r')")]
    end

    subgraph StageA["Stage A: Observe & Detect"]
        DET["detector.py<br/>Seasonality Median + MAD<br/>EWMA Z-Score + SLA Rules"]
    end

    subgraph Gateway["Single Read-Only Gateway"]
        GW["gateway.py<br/>8-Tool Allowlist + Evidence E1..En"]
        SQLV["sql_validator.py<br/>sqlglot Single-SELECT + LIMIT + Timeout"]
        AUD[("audit/audit.jsonl<br/>SHA-256 Hash-Chained")]
        GW --- SQLV
        GW --> AUD
    end

    subgraph StageB["Stage B: Investigate"]
        INV["investigator.py<br/>Claude Tool-Use / Offline Fallback<br/>Hypothesis Board + Injection Scanner"]
    end

    subgraph StageC["Stage C: Diagnose"]
        DIAG["diagnoser.py + confidence.py<br/>Rubric Calibration + Citation Gate"]
    end

    subgraph StageD["Stage D: Recommend"]
        REC["recommender.py<br/>Fixed 10-Action Catalog<br/>Preconditions + Baseline Validation + Rollback"]
    end

    subgraph Gate["Human Approval Gate"]
        AG["approval_gate.py<br/>STOPS at AWAITING_APPROVAL"]
        HUM["Human Decision<br/>approvals/<id>.json"]
        HO["Handoff Ticket (No Execution)<br/>handoff/<id>_handoff.md"]
        AG --> HUM --> HO
    end

    DB --> DET --> INV
    DB --> GW
    LOGS --> GW
    INV <-->|"Untrusted Data Framing"| GW
    INV --> DIAG --> REC --> AG
```

---

## Quick Start

### Windows PowerShell (No `make` Required)
```powershell
# 1. Create .venv and install dependencies
.\scripts\setup.ps1

# 2. Generate 7-day simulated SQLite DBs & JSONL logs for all 6 scenarios
.\scripts\data.ps1

# 3. Run full test suite (38 tests: read-only proofs, security, robustness, stages A-D)
.\scripts\test.ps1

# 4. Run 6-scenario + 20-seed robustness evaluation -> eval/report.md
.\scripts\eval.ps1

# 5. Regenerate reasoning traces, hash-chained audit logs & approval packages
.\scripts\traces.ps1

# 6. Launch live Streamlit demo UI
.\scripts\demo.ps1
```

### Linux / macOS (`Makefile`)
```bash
make setup
make data
make test
make eval
make traces
make demo
```

### Direct Python Entrypoints
```powershell
python -m pulserca.run --scenario 2 --mode offline
python -m pulserca.run --custom-seed 101 --mode offline
python -m pulserca.run --scenario 2 --adversarial --mode offline
python -m pulserca.run_all
python -m pulserca.verify_audit audit/audit.jsonl
python -m pulserca.demo
```

Copy `.env.example` to `.env` to configure `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `INVESTIGATOR_MODE=auto|llm|offline`, `MAX_TOOL_CALLS`, `LLM_MAX_TOKENS`, and `LLM_BUDGET_USD`. When `ANTHROPIC_API_KEY` is absent or unset, `auto` mode runs the deterministic offline investigator cleanly.

---

## Measured Evaluation Results (`eval/report.md`)

### 6 Core Scenarios (Offline Deterministic Mode & LLM Status)
*LLM mode was not run in this environment because `ANTHROPIC_API_KEY` is not set; dual-mode support is verified with mocked Claude tool-use tests in `tests/test_phase3_llm_mode.py`.*

| ID | Scenario | Mode | Cat OK | Comp OK | Onset Δ (m) | EvRel | Calls | Confidence | Runtime (s) | Pass |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Upstream Schema Drift | `offline` | PASS | PASS | 3.0 | 1.00 | 20 | 1.00 (High) | 1.98 | **PASS** |
| 2 | Bad Deploy Join Fan-Out | `offline` | PASS | PASS | 4.0 | 1.00 | 20 | 1.00 (High) | 1.92 | **PASS** |
| 3 | Kafka Partition Skew | `offline` | PASS | PASS | 0.0 | 0.95 | 20 | 0.89 (High) | 1.93 | **PASS** |
| 4 | Upstream Source Outage | `offline` | PASS | PASS | 0.0 | 1.00 | 20 | 1.00 (High) | 1.96 | **PASS** |
| 5 | Warehouse Resource Contention | `offline` | PASS | PASS | 2.0 | 1.00 | 20 | 1.00 (High) | 1.94 | **PASS** |
| 6 | Ambiguous Overlapping Signals | `offline` | PASS | PASS | 1.0 | 1.00 | 20 | 0.32 (Low) | 1.96 | **PASS** |

### 20-Seed Unseen Incident Robustness & Healthy Control
- **20 Random Seeds:** Category Accuracy `100.0%`, Component Accuracy `100.0%`, Mean Onset Error `1.10 min`
- **Healthy-Window Negative Control:** `0/5` false positives (`FPR = 0.0%`)
- **Confidence Calibration Table:**
  - `High (>=0.75)`: 15 cases, mean confidence `0.97`, observed accuracy `100.0%`
  - `Medium (0.55-0.74)`: 2 cases, mean confidence `0.60`, observed accuracy `100.0%`
  - `Low (<0.55)`: 3 cases, mean confidence `0.32`, observed accuracy `100.0%`

---

## Safety Model

1. **Read-Only Storage & SQL Validation:** SQLite opened via `file:...?mode=ro` + `PRAGMA query_only=ON`; logs opened `"r"` only; `sqlglot` enforces single `Select` AST without comments, stacked queries, or mutations, capping `LIMIT <= 500` with a 2s progress-handler timeout.
2. **Gateway & Least Privilege:** Only 8 read-only tools exist in `ALLOWED_TOOLS`; static AST tests verify zero `execute*`/`apply*`/`run_remediation*`/`write*` functions exist in `pulserca/agent/`.
3. **Prompt-Injection Defence:** All tool results sent to LLMs are wrapped in `<UNTRUSTED_PLATFORM_DATA>` tags, scanned/sanitized against injection patterns (`scan_and_sanitize_untrusted_text`), and surfaced as `security_findings` with `[E#]` citations.
4. **Tamper-Evident Audit Chain:** Every tool call is SHA-256 hash-chained in `audit/audit.jsonl` and verifiable via `python -m pulserca.verify_audit <file>`.
5. **Approval Gate & No Executor:** Pipeline always stops at `AWAITING_APPROVAL`. Even after human `APPROVED`, `record_decision` emits only an advisory `handoff/<id>_handoff.md` ticket and performs **0** platform changes.

---

## Demo Instructions

1. Run `.\scripts\demo.ps1` (or `python -m pulserca.demo`).
2. Select **Fixed Scenario (S1-S6)**, **Custom Anomaly (Seeded)**, or **Replay Saved Trace (Offline)** (works with zero DB or API key).
3. Toggle **Injection demo** to inspect how PulseRCA flags and neutralizes adversarial prompt injections while stopping at `AWAITING_APPROVAL`.
4. Review Diagnosis, Lineage Graph, Stage D Remediation Actions (preconditions, baseline-derived validation, rollback), and record a human decision at the Approval Gate.
5. See [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) for a 5-minute walkthrough and judge FAQ.

---

## Limitations & Future Work

- **Simulated Data Surface:** Telemetry and logs are synthetic 1-minute series in SQLite/JSONL rather than live production APIs with scrape jitter or backpressure.
- **Single-Incident Window Clustering:** Stage A currently groups active anomalies into one `Incident`; concurrent independent outages will require graph community clustering.
- **Live LLM Evaluation:** Live Anthropic API runs were not executed in this environment (no API key supplied); mocked end-to-end tool-use tests validate schema repair, budgets, and injection framing.
- **Future Read-Only Production Adapters:** Swap `ReadOnlyGateway` backends with scoped read-only credentials for **Prometheus/Datadog** (metrics), **Airflow/dbt Cloud** (`Viewer` REST APIs), **Kafka AdminClient** (read-only consumer lag), and **Snowflake/BigQuery** (`INFORMATION_SCHEMA` / `QUERY_HISTORY`).

---

## Deliverables

- **Core Code:** [pulserca/](pulserca/), [scripts/](scripts/), [eval/run_eval.py](eval/run_eval.py), [ui/app.py](ui/app.py), [tests/](tests/)
- **System Design:** [docs/DESIGN.md](docs/DESIGN.md)
- **Threat Model:** [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md)
- **Demo Script & FAQ:** [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)
- **Usage & AI Declaration:** [USAGE_DECLARATION.md](USAGE_DECLARATION.md)
- **Evaluation Report:** [eval/report.md](eval/report.md)
- **Committed Sample Outputs:** [samples/](samples/)
- **Approval Packages:** [INC-S1.md](docs/approval_packages/INC-S1.md) .. [INC-S6.md](docs/approval_packages/INC-S6.md), [INC-ADV-S2.md](docs/approval_packages/INC-ADV-S2.md)
- **Reasoning Traces & Hash-Chained Audit Logs:** [traces/](traces/) (`scenario_{1..6}_trace.{md,json}`, `adversarial_s2_trace.{md,json}`, `*_audit.jsonl`)
