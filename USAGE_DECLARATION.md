# Usage & AI Assistance Declaration

## 1. AI Tools Used
- **Google Antigravity:** Used for software design assistance, code generation across `pulserca/`, `scripts/`, `eval/`, `ui/`, and `tests/`, and drafting project documentation.
- **Anthropic Claude API (`anthropic` Python SDK):** Integrated in `pulserca/agent/investigator.py` as the optional Stage B tool-use investigator (`INVESTIGATOR_MODE=auto|llm|offline`, `ANTHROPIC_MODEL`), paired with a deterministic rule-based offline investigator fallback when no API key is configured.

## 2. AI-Generated vs. Human-Reviewed Scope
- **AI-Generated:** Initial implementations of the platform simulator and custom anomaly generator (`pulserca/platform_sim/`), read-only SQLite/SQL validator gateway (`pulserca/tools/`), 4-stage pipeline (`detector.py`, `investigator.py`, `confidence.py`, `diagnoser.py`, `recommender.py`, `approval_gate.py`, `orchestrator.py`), evaluation harness (`eval/run_eval.py`), Streamlit console (`ui/app.py`), PowerShell scripts (`scripts/*.ps1`), tests (`tests/`), and documentation (`docs/`, `README.md`).
- **Human-Reviewed & Verified:** System boundaries, read-only and least-privilege constraints, threat model assertions, confidence rubric calibration, approval-gate handoff workflow, and automated verification via `pytest` and `eval/run_eval.py`.

## 3. Simulated Data Only (No Real Systems or PII)
- All SQLite metrics, `job_runs`, `change_events`, `schema_history`, `lineage_edges`, and JSONL logs in `data/` are synthetically generated from seeded NumPy RNGs (`scripts/generate_platform.py`, `pulserca/platform_sim/custom.py`).
- Zero production databases, live customer tables, proprietary logs, or personal data are accessed or stored.

## 4. Read-Only Guarantee & Zero Remediation Execution
- Every database connection uses SQLite URI `file:...?mode=ro` + `PRAGMA query_only = ON`, `sqlglot` rejects non-`SELECT` or multi-statement queries, logs open in `"r"` mode, and every tool call is SHA-256 hash-chained in `audit/audit.jsonl` with `writes_performed: 0`.
- The automated workflow stops at `AWAITING_APPROVAL`. Human decisions write only a decision record (`approvals/<id>.json`) and, if approved, an advisory change-management ticket (`handoff/<id>_handoff.md`). No remediation executor exists.

## 5. Secrets & Credential Hygiene
- No API keys or credentials are committed anywhere in the repository. `.env` is excluded via `.gitignore`, `.env.example` contains placeholder values only, and `tests/test_security_phase4.py::test_no_secrets_in_audit_or_traces` verifies secrets never leak into audit logs, traces, or reports.
