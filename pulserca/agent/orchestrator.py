"""3-stage PulseRCA orchestrator (Observe/Detect -> Investigate -> Diagnose + Report)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from pulserca.agent.detector import detect_incident
from pulserca.agent.diagnoser import build_diagnosis
from pulserca.agent.investigator import run_investigation
from pulserca.config import AUDIT_LOG_PATH, REPORTS_DIR, get_scenario_paths
from pulserca.models import Diagnosis, Incident, InvestigationResult
from pulserca.tools.gateway import ReadOnlyGateway


@dataclass
class PipelineRunResult:
    incident: Incident
    investigation: InvestigationResult
    diagnosis: Diagnosis
    markdown_report_path: Path
    json_report_path: Path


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

    lines.append("")
    return "\n".join(lines)


def write_diagnosis_reports(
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


def run_pulserca(
    scenario_id: int | None = None,
    db_path: Path | None = None,
    logs_dir: Path | None = None,
    audit_path: Path = AUDIT_LOG_PATH,
    reports_dir: Path = REPORTS_DIR,
    force_offline: bool = False,
) -> PipelineRunResult:
    """Run all 3 stages end-to-end strictly read-only and save reports."""
    if db_path is None or logs_dir is None:
        paths = get_scenario_paths(scenario_id)
        db_path = db_path or paths.db_path
        logs_dir = logs_dir or paths.logs_dir

    # Stage A: Observe & Detect
    incident = detect_incident(db_path=db_path, scenario_id=scenario_id)
    if incident is None:
        raise RuntimeError(f"Stage A detector found no active anomaly in {db_path}")

    # Stage B: Investigate (strictly read-only through gateway)
    with ReadOnlyGateway(db_path=db_path, logs_dir=logs_dir, audit_path=audit_path) as gw:
        investigation = run_investigation(incident=incident, gateway=gw, force_offline=force_offline)

    # Stage C: Diagnose & validate citations
    diagnosis = build_diagnosis(investigation)

    md_path, json_path = write_diagnosis_reports(diagnosis, incident, reports_dir=reports_dir)
    return PipelineRunResult(
        incident=incident,
        investigation=investigation,
        diagnosis=diagnosis,
        markdown_report_path=md_path,
        json_report_path=json_path,
    )
