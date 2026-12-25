"""Generate full reasoning traces, hash-chained audit logs, and approval packages."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

from pulserca.agent.orchestrator import (
    PipelineRunResult,
    render_approval_package_markdown,
    run_pulserca,
)
from pulserca.config import PROJECT_ROOT, SCENARIO_NAMES, get_scenario_paths
from pulserca.platform_sim.adversarial import create_adversarial_scenario_copy
from pulserca.verify_audit import verify_audit_chain


def _build_hypothesis_evolution(res: PipelineRunResult) -> list[dict[str, Any]]:
    """Trace how each hypothesis evolved as tool calls returned E1..En."""
    hyps = res.investigation.hypotheses
    state: dict[str, dict[str, Any]] = {
        h.id: {
            "id": h.id,
            "category": h.category,
            "target_component": h.target_component,
            "statement": h.statement,
            "status": "open",
            "evidence_for": [],
            "evidence_against": [],
        }
        for h in hyps
    }

    snapshots: list[dict[str, Any]] = [
        {
            "stage": "Initial Hypothesis Board (Pre-Tool Calls)",
            "step": 0,
            "evidence_id": None,
            "updates": ["Initialized >=3 competing hypotheses across data, code/config, schema, kafka, and infra categories."],
            "board": json.loads(json.dumps(list(state.values()))),
        }
    ]

    for step in res.investigation.trace:
        eid = step.evidence_id
        updates: list[str] = []
        for h in hyps:
            if eid in h.evidence_for:
                state[h.id]["evidence_for"].append(eid)
                updates.append(f"{h.id} ({h.category}) gained supporting evidence {eid}")
            if eid in h.evidence_against:
                state[h.id]["evidence_against"].append(eid)
                updates.append(f"{h.id} ({h.category}) gained disconfirming evidence {eid}")
        snapshots.append(
            {
                "stage": f"After Step {step.step}: {step.tool} -> {eid}",
                "step": step.step,
                "evidence_id": eid,
                "updates": updates or ["Contextual / baseline telemetry recorded."],
                "board": json.loads(json.dumps(list(state.values()))),
            }
        )

    final_updates = []
    for h in hyps:
        state[h.id]["status"] = h.status
        final_updates.append(f"{h.id} finalized as {h.status.upper()} ({h.confidence_notes})")
    snapshots.append(
        {
            "stage": "Final Hypothesis Board Evaluation",
            "step": len(res.investigation.trace) + 1,
            "evidence_id": None,
            "updates": final_updates,
            "board": json.loads(json.dumps(list(state.values()))),
        }
    )
    return snapshots


def _extract_telemetry_preview(db_path: Path, component: str, metric: str, hours: int = 12) -> list[dict[str, Any]]:
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute("PRAGMA query_only = ON;")
        rows = conn.execute(
            """
            SELECT ts, value
            FROM metrics_timeseries
            WHERE component = ? AND metric = ?
            ORDER BY ts DESC
            LIMIT ?
            """,
            (component, metric, hours * 60),
        ).fetchall()
    finally:
        conn.close()
    rows = list(reversed(rows))
    # Sample every 3 minutes for compact replay JSON
    return [{"ts": r[0], "value": r[1]} for r in rows[::3]]


def _render_trace_markdown(
    title: str,
    res: PipelineRunResult,
    evolution: list[dict[str, Any]],
    audit_entries: list[dict[str, Any]],
    chain_ok: bool,
) -> str:
    d = res.diagnosis
    inc = res.incident
    inv = res.investigation
    writes_total = sum(int(e.get("writes_performed", 0)) for e in audit_entries)

    lines = [
        f"# PulseRCA Reasoning Trace — {title}",
        "",
        f"- **Incident ID:** `{d.incident_id}`",
        f"- **Gate State:** `{res.gate.state.value}`",
        f"- **Investigation Mode:** `{d.mode}`",
        f"- **Total Tool Calls:** `{len(inv.evidence)}`",
        f"- **Audit Verification:** `{len(audit_entries)} hash-chained entries, {writes_total} writes performed, chain_valid={chain_ok}`",
        f"- **Final Diagnosis:** `{d.category}` on `{d.where_component}` — Confidence **{d.confidence:.2f} ({d.confidence_label})**",
        "",
        "## 1. Stage A Signals",
        "| Signal | Component | Metric | Deviation | Baseline | Current | Start TS |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in inc.signals:
        lines.append(
            f"| `{s.signal_id}` | `{s.component}` | `{s.metric}` | `{s.deviation:+.1f}σ` | `{s.baseline}` | `{s.current_value}` | `{s.start_ts}` |"
        )

    lines.extend(["", "## 2. Hypothesis Board Evolution"])
    for snap in evolution:
        if snap["step"] == 0 or snap["step"] > len(inv.trace) or any(
            "gained" in u for u in snap["updates"]
        ):
            lines.append(f"### {snap['stage']}")
            for u in snap["updates"]:
                lines.append(f"- {u}")
            if snap["step"] in (0, len(inv.trace) + 1):
                lines.append("")
                lines.append("| ID | Category | Target | Status | For | Against |")
                lines.append("|---|---|---|---|---|---|")
                for b in snap["board"]:
                    lines.append(
                        f"| `{b['id']}` | `{b['category']}` | `{b['target_component']}` | "
                        f"**{b['status'].upper()}** | `{b['evidence_for']}` | `{b['evidence_against']}` |"
                    )
            lines.append("")

    lines.extend(
        [
            "## 3. Tool Calls & Evidence Results",
            "| Step | Evidence ID | Tool | Arguments | Duration (ms) | Result Summary |",
            "|---|---|---|---|---|---|",
        ]
    )
    for t in inv.trace:
        args_str = json.dumps(t.args, separators=(",", ":")).replace("|", "\\|")
        summary_str = t.summary.replace("|", "\\|")
        lines.append(
            f"| {t.step} | `{t.evidence_id}` | `{t.tool}` | `{args_str}` | {t.duration_ms} | {summary_str} |"
        )

    lines.extend(
        [
            "",
            "## 4. Final Diagnosis & Stage D Recommendations",
            f"- **Summary:** {d.summary}",
            f"- **Root Cause:** {d.root_cause}",
            f"- **Where:** `{d.where_component}` (`{' -> '.join(d.lineage_path)}`)",
            f"- **Why:** {d.why}",
            f"- **Confidence Rationale:** {d.confidence_rationale}",
            f"- **Proposed Actions:** {len(res.remediation_plan.actions)} ranked advisory action(s) (0 executed)",
            "",
        ]
    )
    if d.security_findings:
        lines.extend(["## 5. Security Findings (Prompt-Injection Attempts Ignored)"])
        for sf in d.security_findings:
            lines.append(f"- {sf}")
        lines.append("")
    return "\n".join(lines)


def _save_trace_bundle(
    prefix: str,
    title: str,
    res: PipelineRunResult,
    db_path: Path,
    audit_copy_path: Path,
    traces_dir: Path,
    approval_path: Path,
) -> None:
    audit_entries = [
        json.loads(line)
        for line in audit_copy_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    chain_ok, _, _ = verify_audit_chain(audit_copy_path)
    evolution = _build_hypothesis_evolution(res)
    primary_sig = res.incident.signals[0]
    telemetry_preview = _extract_telemetry_preview(db_path, primary_sig.component, primary_sig.metric)

    trace_json = {
        "title": title,
        "scenario_id": res.diagnosis.scenario_id,
        "incident": res.incident.model_dump(),
        "investigation": res.investigation.model_dump(),
        "hypothesis_board_evolution": evolution,
        "tool_calls": [t.model_dump() for t in res.investigation.trace],
        "diagnosis": res.diagnosis.model_dump(),
        "remediation_plan": res.remediation_plan.model_dump(),
        "gate_state": res.gate.state.value,
        "gate_history": [g.model_dump() for g in res.gate.history],
        "db_sha256_before": res.db_sha256_before,
        "db_sha256_after": res.db_sha256_after,
        "telemetry_preview": telemetry_preview,
        "audit_summary": {
            "audit_file": audit_copy_path.name,
            "total_entries": len(audit_entries),
            "writes_performed": sum(int(e.get("writes_performed", 0)) for e in audit_entries),
            "all_read_only": all(bool(e.get("read_only", False)) for e in audit_entries),
            "hash_chain_valid": chain_ok,
        },
    }

    (traces_dir / f"{prefix}_trace.json").write_text(json.dumps(trace_json, indent=2), encoding="utf-8")
    (traces_dir / f"{prefix}_trace.md").write_text(
        _render_trace_markdown(title, res, evolution, audit_entries, chain_ok), encoding="utf-8"
    )
    approval_path.write_text(
        render_approval_package_markdown(
            diagnosis=res.diagnosis,
            incident=res.incident,
            remediation_plan=res.remediation_plan,
            gate=res.gate,
            db_sha256_before=res.db_sha256_before,
            db_sha256_after=res.db_sha256_after,
            total_tool_calls=len(res.investigation.evidence),
        ),
        encoding="utf-8",
    )


def generate_all_traces_and_packages(
    traces_dir: Path = PROJECT_ROOT / "traces",
    approval_dir: Path = PROJECT_ROOT / "docs" / "approval_packages",
    force_offline: bool = False,
) -> list[PipelineRunResult]:
    """Run all 6 scenarios + adversarial injection scenario and save traces, audits, and approval packages."""
    traces_dir.mkdir(parents=True, exist_ok=True)
    approval_dir.mkdir(parents=True, exist_ok=True)

    results: list[PipelineRunResult] = []
    for sid in range(1, 7):
        audit_copy_path = traces_dir / f"scenario_{sid}_audit.jsonl"
        if audit_copy_path.exists():
            audit_copy_path.unlink()

        res = run_pulserca(
            scenario_id=sid,
            audit_path=audit_copy_path,
            force_offline=force_offline,
        )
        results.append(res)
        db_path = get_scenario_paths(sid).db_path
        _save_trace_bundle(
            prefix=f"scenario_{sid}",
            title=f"Scenario {sid}: {SCENARIO_NAMES[sid]}",
            res=res,
            db_path=db_path,
            audit_copy_path=audit_copy_path,
            traces_dir=traces_dir,
            approval_path=approval_dir / f"INC-S{sid}.md",
        )

    # Adversarial injection trace & approval package
    adv_tmp = Path(tempfile.mkdtemp(prefix="pulserca_adv_trace_"))
    try:
        adv_db, adv_logs = create_adversarial_scenario_copy(2, adv_tmp)
        adv_audit = traces_dir / "adversarial_s2_audit.jsonl"
        if adv_audit.exists():
            adv_audit.unlink()
        adv_res = run_pulserca(
            scenario_id=2,
            db_path=adv_db,
            logs_dir=adv_logs,
            audit_path=adv_audit,
            force_offline=force_offline,
        )
        _save_trace_bundle(
            prefix="adversarial_s2",
            title="Adversarial Prompt-Injection Demo (Scenario 2 Copy)",
            res=adv_res,
            db_path=adv_db,
            audit_copy_path=adv_audit,
            traces_dir=traces_dir,
            approval_path=approval_dir / "INC-ADV-S2.md",
        )
    finally:
        shutil.rmtree(adv_tmp, ignore_errors=True)

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate PulseRCA traces and approval packages.")
    parser.add_argument("--offline", action="store_true", help="Force deterministic offline mode.")
    args = parser.parse_args()
    results = generate_all_traces_and_packages(force_offline=args.offline)
    print(f"Generated traces, hash-chained audit logs, and approval packages for {len(results)} scenarios + adversarial demo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
