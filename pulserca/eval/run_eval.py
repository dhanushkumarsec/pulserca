"""Evaluation harness comparing PulseRCA diagnoses against ground truth across all 6 scenarios."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pulserca.agent.diagnoser import validate_citations
from pulserca.agent.orchestrator import run_pulserca
from pulserca.config import PROJECT_ROOT, get_scenario_paths


def _parse_iso(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def evaluate_all(
    report_path: Path = PROJECT_ROOT / "eval" / "report.md",
    force_offline: bool = False,
) -> list[dict[str, Any]]:
    """Run all 6 scenarios, score against ground_truth.json, print table, and write eval/report.md."""
    rows: list[dict[str, Any]] = []

    for sid in range(1, 7):
        paths = get_scenario_paths(sid)
        assert paths.ground_truth_path is not None
        gt = json.loads(paths.ground_truth_path.read_text(encoding="utf-8"))

        res = run_pulserca(scenario_id=sid, force_offline=force_offline)
        d = res.diagnosis
        valid_ids = {e.evidence_id for e in res.investigation.evidence}
        citations_ok = True
        try:
            validate_citations(d, valid_ids)
        except Exception:
            citations_ok = False

        cat_ok = d.category == gt["category"]
        acceptable_comps = set(gt.get("acceptable_components", [gt["component"]]))
        acceptable_comps.add(gt["component"])
        comp_ok = d.where_component in acceptable_comps

        tol_min = 30.0 if gt["category"] == "ambiguous" else 20.0
        time_diff_min = abs((_parse_iso(d.estimated_onset_ts) - _parse_iso(gt["time"])).total_seconds()) / 60.0
        time_ok = time_diff_min <= tol_min

        sup_count = sum(1 for ev in d.evidence if ev.relation == "supports")
        evidence_rel = round(min(1.0, (0.5 if citations_ok else 0.0) + min(0.5, sup_count * 0.15)), 2)

        expected_label = gt.get("expected_confidence_label", "High")
        if expected_label == "Low":
            cal_ok = d.confidence_label == "Low" and len(d.ranked_hypotheses) >= 2
        else:
            cal_ok = d.confidence_label == "High" and d.confidence >= 0.75

        overall_pass = cat_ok and comp_ok and time_ok and citations_ok and cal_ok

        rows.append(
            {
                "scenario_id": sid,
                "name": gt["name"],
                "expected_category": gt["category"],
                "pred_category": d.category,
                "category_ok": cat_ok,
                "expected_component": gt["component"],
                "pred_component": d.where_component,
                "component_ok": comp_ok,
                "time_diff_min": round(time_diff_min, 1),
                "time_ok": time_ok,
                "evidence_relevance": evidence_rel,
                "tool_calls": d.total_tool_calls,
                "confidence": d.confidence,
                "confidence_label": d.confidence_label,
                "expected_conf": expected_label,
                "calibration_ok": cal_ok,
                "citations_ok": citations_ok,
                "pass": overall_pass,
                "mode": d.mode,
            }
        )

    # Print console table
    header = (
        f"{'ID':<3} {'Scenario':<30} {'CatOK':<6} {'CompOK':<7} {'dt(m)':<7} "
        f"{'EvRel':<6} {'Calls':<6} {'Conf':<13} {'CalOK':<6} {'PASS'}"
    )
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['scenario_id']:<3} {r['name']:<30} {str(r['category_ok']):<6} "
            f"{str(r['component_ok']):<7} {r['time_diff_min']:<7.1f} {r['evidence_relevance']:<6.2f} "
            f"{r['tool_calls']:<6} {r['confidence']:.2f} ({r['confidence_label']:<6}) "
            f"{str(r['calibration_ok']):<6} {r['pass']}"
        )

    passed = sum(1 for r in rows if r["pass"])
    print(f"\nPassed {passed}/{len(rows)} scenarios.")

    # Save eval/report.md
    report_path.parent.mkdir(parents=True, exist_ok=True)
    md_lines = [
        "# PulseRCA Evaluation Report",
        "",
        f"- **Scenarios Passed:** {passed}/{len(rows)}",
        f"- **Mode:** `{rows[0]['mode'] if rows else 'unknown'}`",
        "",
        "| ID | Scenario | Expected Category | Predicted Category | Cat OK | Component OK | Onset Δ (min) | Evidence Rel | Tool Calls | Confidence | Calibration OK | Pass |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        md_lines.append(
            f"| {r['scenario_id']} | {r['name']} | `{r['expected_category']}` | `{r['pred_category']}` | "
            f"{'PASS' if r['category_ok'] else 'FAIL'} | {'PASS' if r['component_ok'] else 'FAIL'} | "
            f"{r['time_diff_min']} | {r['evidence_relevance']:.2f} | {r['tool_calls']} | "
            f"{r['confidence']:.2f} ({r['confidence_label']}) | {'PASS' if r['calibration_ok'] else 'FAIL'} | "
            f"**{'PASS' if r['pass'] else 'FAIL'}** |"
        )
    md_lines.append("")
    report_path.write_text("\n".join(md_lines), encoding="utf-8")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PulseRCA evaluation across all 6 scenarios.")
    parser.add_argument("--offline", action="store_true", help="Force deterministic offline mode.")
    args = parser.parse_args()
    rows = evaluate_all(force_offline=args.offline)
    passed = sum(1 for r in rows if r["pass"])
    return 0 if passed >= 5 else 1


if __name__ == "__main__":
    sys.exit(main())
