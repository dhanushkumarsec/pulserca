"""3-stage PulseRCA orchestrator (Observe/Detect -> Investigate -> Diagnose + Report)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from pulserca.agent.approval_gate import ApprovalGateMachine, GateState
from pulserca.agent.detector import detect_incident
from pulserca.agent.diagnoser import build_diagnosis
from pulserca.agent.investigator import run_investigation
from pulserca.agent.recommender import build_remediation_plan
from pulserca.config import AUDIT_LOG_PATH, REPORTS_DIR, get_scenario_paths
from pulserca.models import Diagnosis, Incident, InvestigationResult, RemediationPlan
from pulserca.tools.gateway import ReadOnlyGateway


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class PipelineRunResult:
    incident: Incident
    investigation: InvestigationResult
    diagnosis: Diagnosis
    remediation_plan: RemediationPlan
    gate: ApprovalGateMachine
    markdown_report_path: Path
    json_report_path: Path
    approval_package_md_path: Path | None = None
    approval_package_json_path: Path | None = None
    db_sha256_before: str = ""
    db_sha256_after: str = ""


def render_markdown_report(diagnosis: Diagnosis, incident: Incident) -> str:
    """Render a human-readable Markdown RCA report."""
    lines = [
        f"# PulseRCA Incident Report: {diagnosis.incident_id}",
        "",
        f"- **Scenario:** {diagnosis.scenario_id if diagnosis.scenario_id is not None else 'Default'}",
        f"- **Category:** `{diagnosis.category}`",
        f"- **Root-Cause Component:** `{diagnosis.where_component}`",
        f"- **Estimated Onset:** `{diagnosis.estimated_onset_ts}`",
        f"- **Confidence:** **{diagnosis.confidence:.2f} ({diagnosis.confidence_label})**",
        f"- **Investigation Mode:** `{diagnosis.mode}` ({diagnosis.total_tool_calls} read-only tool calls)",
        f"- **Generated At:** `{diagnosis.generated_at}`",
        "",
        "## Executive Summary",
        diagnosis.summary,
        "",
        "## Root Cause (What)",
        diagnosis.root_cause,
        "",
        "## Location & Lineage Path (Where)",
        f"- **Component:** `{diagnosis.where_component}`",
        f"- **Lineage Path:** `{' -> '.join(diagnosis.lineage_path)}`",
        f"- **Blast Radius:** {', '.join(f'`{c}`' for c in diagnosis.blast_radius) or 'None identified'}",
        "",
        "## Causal Explanation (Why)",
        diagnosis.why,
        "",
        "### Timeline",
        "| Timestamp | Component | Event | Evidence |",
        "|---|---|---|---|",
    ]
    for step in diagnosis.causal_chain:
        lines.append(f"| `{step.ts}` | `{step.component}` | {step.event} | `{step.evidence_id}` |")

    lines.extend(
        [
            "",
            "## Detected Signals (Stage A)",
            "| Signal | Component | Metric | Deviation | Baseline | Recent | Method |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for sig in incident.signals[:10]:
        lines.append(
            f"| `{sig.signal_id}` | `{sig.component}` | `{sig.metric}` | `{sig.deviation:+.1f}σ` | "
            f"`{sig.baseline}` | `{sig.current_value}` | `{sig.detection_method}` |"
        )

    lines.extend(
        [
            "",
            "## Evidence Table",
            "| ID | Relation | Source | Finding |",
            "|---|---|---|---|",
        ]
    )
    for ev in diagnosis.evidence:
        finding_clean = ev.finding.replace("|", "\\|")
        lines.append(f"| `{ev.evidence_id}` | `{ev.relation}` | `{ev.source}` | {finding_clean} |")

    lines.extend(["", "## Ranked Hypotheses"])
    for rh in diagnosis.ranked_hypotheses:
        lines.append(
            f"{rh.rank}. **[{rh.status.upper()}]** `{rh.category}` (`{rh.target_component}`, score={rh.score:.2f}) — "
            f"{rh.hypothesis} (for: {rh.supporting_evidence_ids}, against: {rh.contradicting_evidence_ids})"
        )

    lines.extend(["", "## Hypotheses Ruled Out"])
    if diagnosis.hypotheses_ruled_out:
        for ro in diagnosis.hypotheses_ruled_out:
            lines.append(
                f"- **`{ro.category}`**: {ro.hypothesis} — *Reason:* {ro.reason} (evidence: {ro.evidence_ids})"
            )
    else:
        lines.append("- None fully refuted.")

    lines.extend(
        [
            "",
            "## Confidence Rubric",
            diagnosis.confidence_rationale,
            "",
            "## Unknowns",
        ]
    )
    for u in diagnosis.unknowns or ["None noted."]:
        lines.append(f"- {u}")

    lines.extend(["", "## Recommended Actions (Advisory Only — Never Executed)"])
    for act in diagnosis.recommended_actions:
        lines.append(f"- {act}")

    if diagnosis.security_findings:
        lines.extend(["", "## Security Findings (Untrusted Input / Prompt-Injection Attempts)"])
        for sf in diagnosis.security_findings:
            lines.append(f"- {sf}")

    lines.append("")
    return "\n".join(lines)


def save_diagnosis_reports(
    diagnosis: Diagnosis,
    incident: Incident,
    reports_dir: Path = REPORTS_DIR,
) -> tuple[Path, Path]:
    """Write reports/<incident_id>.md and .json."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = reports_dir / f"{diagnosis.incident_id}.md"
    json_path = reports_dir / f"{diagnosis.incident_id}.json"

    md_path.write_text(render_markdown_report(diagnosis, incident), encoding="utf-8")
    json_path.write_text(diagnosis.model_dump_json(indent=2), encoding="utf-8")
    return md_path, json_path


def render_approval_package_markdown(
    diagnosis: Diagnosis,
    incident: Incident,
    remediation_plan: RemediationPlan,
    gate: ApprovalGateMachine,
    db_sha256_before: str,
    db_sha256_after: str,
    total_tool_calls: int,
) -> str:
    """Render full Phase 2 Change Approval Package Markdown."""
    mode_label = "LLM" if diagnosis.mode in {"llm", "claude"} else "Offline"
    lines = [
        f"# PulseRCA Approval Package: {diagnosis.incident_id}",
        "",
        f"> **Gate State:** `{gate.state.value}` — PulseRCA is strictly read-only and never executes remediation steps.",
        "",
        "## 1. Executive Summary (What / Where / Why)",
        f"- **What happened:** {diagnosis.root_cause}",
        f"- **Where it originated:** `{diagnosis.where_component}` along `{' -> '.join(diagnosis.lineage_path)}` (blast radius: {', '.join(f'`{c}`' for c in diagnosis.blast_radius) or 'Isolated'})",
        f"- **Why it propagated:** {diagnosis.why}",
        f"- **Plain-Language Summary:** {diagnosis.summary}",
        "",
        "## 2. Diagnosis, Confidence Rubric & Evidence",
        f"- **Incident ID:** `{diagnosis.incident_id}`",
        f"- **Category:** `{diagnosis.category}`",
        f"- **Estimated Onset (UTC):** `{diagnosis.estimated_onset_ts}`",
        f"- **Confidence:** **{diagnosis.confidence:.2f} ({diagnosis.confidence_label})**",
        f"- **Confidence Rubric Breakdown:** {diagnosis.confidence_rationale}",
        "",
        "| Evidence ID | Relation | Source | Finding |",
        "|---|---|---|---|",
    ]
    for ev in diagnosis.evidence:
        finding_clean = ev.finding.replace("|", "\\|")
        lines.append(f"| `{ev.evidence_id}` | `{ev.relation}` | `{ev.source}` | {finding_clean} |")

    lines.extend(["", "## 3. Hypotheses Ruled Out"])
    if diagnosis.hypotheses_ruled_out:
        for ro in diagnosis.hypotheses_ruled_out:
            lines.append(
                f"- **`{ro.category}`**: {ro.hypothesis} — *Reason:* {ro.reason} (evidence: {ro.evidence_ids})"
            )
    else:
        lines.append("- None fully refuted.")

    lines.extend(["", "## 4. Ranked Remediation Actions (Advisory Only)"])
    if remediation_plan.no_corrective_action_reason:
        lines.append(f"> **No Corrective Action Proposed:** {remediation_plan.no_corrective_action_reason}")
        lines.append("")

    for act in remediation_plan.actions:
        lines.extend(
            [
                f"### Rank {act.rank}: {act.title} (`{act.id}` · `{act.type}`)",
                f"- **Description:** {act.description}",
                f"- **Risk Level:** **{act.risk_level}** — {act.risk_rationale}",
                f"- **Action Confidence:** `{act.confidence:.2f}` (bounded by diagnosis confidence `{diagnosis.confidence:.2f}`)",
                f"- **Suggested Owner / Effort:** `{act.suggested_owner}` ({act.estimated_effort})",
                f"- **Supporting Evidence:** {', '.join(f'`{e}`' for e in act.supporting_evidence_ids)}",
                f"- **Impact:** Affected assets: {', '.join(f'`{a}`' for a in act.impact.affected_assets)} | Blast radius: {', '.join(f'`{b}`' for b in act.impact.downstream_blast_radius) or 'Isolated'} | Business effect: {act.impact.expected_business_effect} | Estimated downtime: {act.impact.estimated_downtime}",
                "- **Preconditions (Read-Only Verified):**",
            ]
        )
        for pre in act.preconditions:
            lines.append(
                f"  - `[{pre.status.upper()}]` **{pre.name}**: {pre.verification_detail} (evidence: {pre.evidence_ids})"
            )
        lines.extend(
            [
                f"- **Validation Approach:** Monitor `{act.validation_approach.component}.{act.validation_approach.metric}` (baseline `{act.validation_approach.baseline_value}`) for `{act.validation_approach.observation_window}` — {act.validation_approach.success_threshold} (verifier: `{act.validation_approach.verifier_role}`)",
                f"- **Rollback Plan (Max `{act.rollback_plan.max_time_to_rollback}`, Maker: `{act.rollback_plan.decision_maker}`):** {'; '.join(act.rollback_plan.steps)} | Triggers: {'; '.join(act.rollback_plan.trigger_conditions)}",
                "",
            ]
        )

    lines.extend(["## 5. Open Questions / Unknowns"])
    for u in diagnosis.unknowns or ["None identified."]:
        lines.append(f"- {u}")

    if diagnosis.security_findings:
        lines.extend(["", "## Security Findings (Untrusted Data / Injection Attempts)"])
        for sf in diagnosis.security_findings:
            lines.append(f"- {sf}")

    lines.extend(
        [
            "",
            "## 6. Audit Summary",
            f"- **Investigation Mode:** `{mode_label}` (`{diagnosis.mode}`)",
            f"- **Tool Calls Executed:** `{total_tool_calls}`",
            "- **Writes Performed:** `0`",
            f"- **DB SHA-256 Before:** `{db_sha256_before}`",
            f"- **DB SHA-256 After:** `{db_sha256_after}` (Unchanged: `{db_sha256_before == db_sha256_after}`)",
            "",
            "## 7. Human Approval Block",
            "",
            "| Field | Value |",
            "|---|---|",
            "| **Decision** | `[ ] Approve`  /  `[ ] Reject`  /  `[ ] Request more investigation` |",
            "| **Approver** | `______________________________` |",
            "| **Timestamp (UTC)** | `______________________________` |",
            "| **Comment** | `______________________________` |",
            "",
        ]
    )
    return "\n".join(lines)


def save_approval_package(
    diagnosis: Diagnosis,
    incident: Incident,
    remediation_plan: RemediationPlan,
    gate: ApprovalGateMachine,
    db_sha256_before: str,
    db_sha256_after: str,
    total_tool_calls: int,
    reports_dir: Path = REPORTS_DIR,
) -> tuple[Path, Path]:
    """Write reports/<incident_id>_approval_package.md and .json."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = reports_dir / f"{diagnosis.incident_id}_approval_package.md"
    json_path = reports_dir / f"{diagnosis.incident_id}_approval_package.json"

    md_text = render_approval_package_markdown(
        diagnosis=diagnosis,
        incident=incident,
        remediation_plan=remediation_plan,
        gate=gate,
        db_sha256_before=db_sha256_before,
        db_sha256_after=db_sha256_after,
        total_tool_calls=total_tool_calls,
    )
    payload = {
        "incident_id": diagnosis.incident_id,
        "gate_state": gate.state.value,
        "gate_history": [t.model_dump() for t in gate.history],
        "executive_summary": {
            "what": diagnosis.root_cause,
            "where": diagnosis.where_component,
            "lineage_path": diagnosis.lineage_path,
            "why": diagnosis.why,
            "summary": diagnosis.summary,
        },
        "diagnosis": diagnosis.model_dump(),
        "remediation_plan": remediation_plan.model_dump(),
        "audit_summary": {
            "mode": diagnosis.mode,
            "total_tool_calls": total_tool_calls,
            "writes_performed": 0,
            "db_sha256_before": db_sha256_before,
            "db_sha256_after": db_sha256_after,
            "checksum_unchanged": db_sha256_before == db_sha256_after,
        },
        "approval_block": {
            "options": ["Approve", "Reject", "Request more investigation"],
            "approver": None,
            "timestamp": None,
            "comment": None,
        },
    }
    md_path.write_text(md_text, encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return md_path, json_path


def run_pulserca(
    scenario_id: int | None = None,
    db_path: Path | None = None,
    logs_dir: Path | None = None,
    audit_path: Path = AUDIT_LOG_PATH,
    reports_dir: Path = REPORTS_DIR,
    force_offline: bool = False,
    mode: str | None = None,
) -> PipelineRunResult:
    """Run Stages A->B->C->D end-to-end strictly read-only and stop at AWAITING_APPROVAL."""
    if db_path is None or logs_dir is None:
        paths = get_scenario_paths(scenario_id)
        db_path = db_path or paths.db_path
        logs_dir = logs_dir or paths.logs_dir

    db_hash_before = _sha256(db_path)

    # Stage A: Observe & Detect
    incident = detect_incident(db_path=db_path, scenario_id=scenario_id)
    if incident is None:
        raise RuntimeError(f"Stage A detector found no active anomaly in {db_path}")

    gate = ApprovalGateMachine(incident_id=incident.incident_id, initial_state=GateState.DETECTED)

    # Stage B (Investigate), Stage C (Diagnose), Stage D (Recommend) strictly read-only through gateway
    with ReadOnlyGateway(db_path=db_path, logs_dir=logs_dir, audit_path=audit_path) as gw:
        investigation = run_investigation(
            incident=incident, gateway=gw, force_offline=force_offline, mode=mode
        )
        gate.transition(GateState.INVESTIGATED, actor="pulserca.investigator", note=f"mode={investigation.mode}")

        diagnosis = build_diagnosis(investigation)
        gate.transition(GateState.DIAGNOSED, actor="pulserca.diagnoser", note=f"confidence={diagnosis.confidence}")

        remediation_plan, extra_ev = build_remediation_plan(
            incident=incident,
            diagnosis=diagnosis,
            evidence=investigation.evidence,
            gateway=gw,
        )
        if extra_ev:
            investigation.evidence.extend(extra_ev)
        gate.transition(
            GateState.RECOMMENDED,
            actor="pulserca.recommender",
            note=f"{len(remediation_plan.actions)} ranked advisory action(s) generated.",
        )

    gate.transition(
        GateState.AWAITING_APPROVAL,
        actor="pulserca.orchestrator",
        note="Automated workflow stopped at human approval gate; 0 writes performed.",
    )
    db_hash_after = _sha256(db_path)

    md_path, json_path = save_diagnosis_reports(diagnosis, incident, reports_dir=reports_dir)
    pkg_md_path, pkg_json_path = save_approval_package(
        diagnosis=diagnosis,
        incident=incident,
        remediation_plan=remediation_plan,
        gate=gate,
        db_sha256_before=db_hash_before,
        db_sha256_after=db_hash_after,
        total_tool_calls=len(investigation.evidence),
        reports_dir=reports_dir,
    )
    return PipelineRunResult(
        incident=incident,
        investigation=investigation,
        diagnosis=diagnosis,
        remediation_plan=remediation_plan,
        gate=gate,
        markdown_report_path=md_path,
        json_report_path=json_path,
        approval_package_md_path=pkg_md_path,
        approval_package_json_path=pkg_json_path,
        db_sha256_before=db_hash_before,
        db_sha256_after=db_hash_after,
    )
