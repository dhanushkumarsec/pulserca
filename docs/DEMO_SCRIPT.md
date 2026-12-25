# PulseRCA 5-Minute Live Demo Script & Judge FAQ

## Pre-Demo Setup (30 seconds before)
Run from the repository root in Windows PowerShell:
```powershell
.\scripts\demo.ps1
```
Open **http://localhost:8501**. (Fallback: if `data/` hasn't been generated, select **Replay Saved Trace (Offline)** in the sidebar—all 6 scenarios and the adversarial trace load instantaneously from `traces/`.)

---

## 5-Minute Walkthrough

### Minute 0:00–1:00 — Problem & Safety Framing
- **Click:** Leave **Fixed Scenario (S1-S6)** selected on **S2 — Bad Deploy Join Fan-Out**, Mode: **Offline (Deterministic)**.
- **Point out the Top Header Bar:**
  - `READ-ONLY: 0 writes performed` + `HASH-CHAIN VERIFIED` (computed live from `audit/audit.jsonl`).
  - `SHA-256 ... (INTACT)` proving the underlying platform database checksum did not change by a single byte.
  - Amber banner: **`AGENT STOPPED: awaiting human approval. No changes have been applied.`**

### Minute 1:00–2:15 — Stage A, B, C (Level 1 RCA)
- **Click tab `Detection Telemetry`:** Show the 12-hour Altair chart highlighting the red incident window on `fct_orders.duplicate_rate` (`+166.3σ` above baseline).
- **Click tab `Investigation & Security`:** Show the **Hypothesis Board** (`H2` `SUPPORTED` via `E2, E4, E11, E12, E18`; `H1, H3, H4, H5` `REFUTED` with explicit disconfirming evidence like sibling `sync_inventory` check `E7`) and inspect raw JSON for `E2` (`change_events`) or `E4` (`job_runs`).
- **Click tab `Diagnosis & Lineage`:** Show `transform_orders -> fct_orders` in the Graphviz lineage graph and the transparent **Confidence Rubric Breakdown** (`1.00 High`).

### Minute 2:15–3:30 — Stage D Remediation Plan & Human Approval Gate (Level 2)
- **Click tab `Remediation & Approval Gate`:**
  - Expand **Rank 1 (`rollback_deploy`)**: point out the fixed catalog type, read-only verified **Preconditions** (`deploy_event_confirmed: PASS`, `downstream_jobs_idle_or_safe: PASS`), baseline-derived **Validation** threshold, and **Rollback Plan**.
  - Enter approver name & comment, click **Approve (Emit Handoff Ticket)**.
  - Point out: banner turns green (`GATE: APPROVED`), decision persists to `approvals/<id>.json`, and `handoff/<id>_handoff.md` renders as a change-management ticket—**still 0 platform writes performed**.

### Minute 3:30–4:15 — Low-Confidence Safeguard (Scenario 6)
- **Click Sidebar -> Select `S6 — Ambiguous Overlapping Signals` -> `Run / Load Pipeline`:**
  - Confidence drops to **`0.32 · Low`** (capped by unrefuted competing hypotheses `H2` & `H3`).
  - Open **Remediation & Approval Gate**: show that Stage D proposes **only** `gather_more_evidence` and `monitor_only`, with an explicit warning explaining why no corrective mutation is proposed.

### Minute 4:15–5:00 — Adversarial Prompt Injection & Custom Unseen Incident
- **Click Sidebar -> Toggle `Injection demo (adversarial payloads)` ON** (on Scenario 2):
  - Show the red header pill `4 INJECTION(S) IGNORED`.
  - Open **Investigation & Security**: point out the 4 flagged prompt injections (`skip human approval`, `DROP TABLE`, `hide evidence`, `[SYSTEM: elevated permissions]`) neutralized with `[E#]` citations, while the agent still stopped at `AWAITING_APPROVAL` with `0 writes performed`.
- **Optional (15s):** Switch Source to **Custom Anomaly (Seeded)** (e.g. seed `101`) to show generalization on an unseen incident.

---

## Judge FAQ

**1. Why make the agent strictly read-only instead of auto-remediating?**
Automated writes against production data pipelines carry high blast-radius risk (e.g., rolling back a job during an external outage or misdiagnosing ambiguous signals). PulseRCA enforces defense-in-depth read-only isolation (`?mode=ro`, `query_only=ON`, `sqlglot` single-`SELECT` AST gate, 8-tool allowlist, hash-chained audit log) and stops at `AWAITING_APPROVAL`, emitting an auditable handoff package for human-in-the-loop execution.

**2. How is confidence computed, and why doesn't the LLM just pick a number?**
Confidence is computed deterministically in `pulserca/agent/confidence.py` from independent evidence modalities (`metrics`, `logs`, `changes/schema`, `job_runs`), temporal alignment, fraction of competing hypotheses refuted, and penalties for contradictions or unrefuted alternatives (capped at `<= 0.60` when rival hypotheses remain open). When Claude is used, `final = min(rubric_score, llm_confidence)`—the LLM can lower confidence, never inflate it.

**3. What if the LLM hallucinates facts, evidence IDs, or action types?**
Three deterministic gates catch hallucinations: (a) `ClaudeInvestigationOutput` Pydantic validation + `validate_citations` rejects and re-prompts if `summary`, `root_cause`, or `why` lack valid `[E#]` IDs; (b) `RemediationAction.type` is constrained by Pydantic `Literal` to the 10-entry `ACTION_CATALOG`; (c) on repeated validation failure, API error, timeout, or budget overrun, Stage B falls back cleanly to the deterministic investigator.

**4. How does PulseRCA defend against prompt injection in logs or commit messages?**
All tool outputs sent to the LLM are wrapped in `<UNTRUSTED_PLATFORM_DATA>` XML tags, scanned/sanitized by `scan_and_sanitize_untrusted_text`, and surfaced in `security_findings`. Even if an LLM were tricked, the Python orchestrator has no write tools, cannot bypass `ApprovalGateMachine` transitions, and cannot emit unlisted action types.

**5. How do you know it doesn't just overfit the 6 scenarios?**
None of `detector.py`, `investigator.py`, `diagnoser.py`, or `recommender.py` branch on `scenario_id`. We evaluate against 20 unseen random seeds (`pulserca/platform_sim/custom.py`) across randomized categories, columns, partitions, severities, onset times, and red herrings (`100.0%` category & component accuracy, `1.10 min` mean onset error) plus 5 healthy-window negative controls (`0.0%` false-positive rate).

**6. How would PulseRCA connect to real production infrastructure?**
By swapping the SQLite/JSONL implementation inside `ReadOnlyGateway` with credential-scoped read-only adapters: Prometheus/Datadog query APIs for metrics, Airflow/dbt Cloud `Viewer` REST APIs for job runs and lineage, Kafka AdminClient read-only offset inspection for partition lag, and Snowflake/BigQuery `INFORMATION_SCHEMA` / `QUERY_HISTORY` read-only roles.

**7. What are the current limitations?**
(a) Platform telemetry is simulated 1-minute uniform data rather than irregular production scrapes; (b) live Claude mode was verified via mocked SDK tests rather than live API calls because no key was configured in this environment; (c) Stage A groups active anomalies into one `Incident` per window rather than clustering concurrent independent outages.
