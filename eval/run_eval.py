"""Evaluation harness: 6 fixed scenarios (Offline + LLM) + 20-seed custom robustness + healthy control."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pulserca.agent.detector import detect_incident
from pulserca.agent.diagnoser import validate_citations
from pulserca.agent.orchestrator import run_pulserca
from pulserca.config import PROJECT_ROOT, get_anthropic_api_key, get_scenario_paths
from pulserca.platform_sim.custom import generate_custom_incident, generate_healthy_platform


def _parse_iso(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _eval_single_mode(mode: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sid in range(1, 7):
        paths = get_scenario_paths(sid)
        assert paths.ground_truth_path is not None
        gt = json.loads(paths.ground_truth_path.read_text(encoding="utf-8"))

        t0 = time.monotonic()
        res = run_pulserca(scenario_id=sid, force_offline=(mode == "offline"), mode=mode)
        elapsed = round(time.monotonic() - t0, 2)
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
                "tokens": d.llm_tokens_in + d.llm_tokens_out,
                "cost_usd": d.llm_cost_usd,
                "runtime_sec": elapsed,
                "pass": overall_pass,
                "mode": d.mode,
                "fallback_reason": d.fallback_reason,
                "status": "ran",
            }
        )
    return rows


def evaluate_robustness(
    num_seeds: int = 20,
    healthy_seeds: int = 5,
    start_seed: int = 100,
) -> dict[str, Any]:
    """Evaluate 20 unseen seeded incidents + healthy-window negative controls."""
    tmp_root = Path(tempfile.mkdtemp(prefix="pulserca_robust_"))
    custom_rows: list[dict[str, Any]] = []
    healthy_false_positives = 0

    try:
        for i in range(num_seeds):
            seed = start_seed + i
            sdir = tmp_root / f"custom_{seed}"
            db_path, logs_dir, gt = generate_custom_incident(sdir, seed=seed)
            res = run_pulserca(
                scenario_id=None,
                db_path=db_path,
                logs_dir=logs_dir,
                audit_path=tmp_root / "audit.jsonl",
                reports_dir=tmp_root / "reports",
                force_offline=True,
            )
            d = res.diagnosis
            cat_ok = d.category == gt["category"]
            comp_ok = d.where_component in set(gt.get("acceptable_components", [gt["component"]]))
            onset_err = abs((_parse_iso(d.estimated_onset_ts) - _parse_iso(gt["time"])).total_seconds()) / 60.0
            custom_rows.append(
                {
                    "seed": seed,
                    "expected_category": gt["category"],
                    "pred_category": d.category,
                    "cat_ok": cat_ok,
                    "comp_ok": comp_ok,
                    "onset_err_min": round(onset_err, 1),
                    "confidence": d.confidence,
                    "confidence_label": d.confidence_label,
                    "expected_conf": gt["expected_confidence_label"],
                }
            )

        for j in range(healthy_seeds):
            h_seed = 900 + j
            hdir = tmp_root / f"healthy_{h_seed}"
            db_path, _ = generate_healthy_platform(hdir, seed=h_seed)
            inc = detect_incident(db_path=db_path, scenario_id=None)
            if inc is not None:
                healthy_false_positives += 1
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    cat_acc = sum(1 for r in custom_rows if r["cat_ok"]) / max(1, len(custom_rows))
    comp_acc = sum(1 for r in custom_rows if r["comp_ok"]) / max(1, len(custom_rows))
    mean_onset_err = sum(r["onset_err_min"] for r in custom_rows) / max(1, len(custom_rows))

    # Calibration / reliability buckets
    buckets = [
        ("High (>=0.75)", lambda c: c >= 0.75),
        ("Medium (0.55-0.74)", lambda c: 0.55 <= c < 0.75),
        ("Low (<0.55)", lambda c: c < 0.55),
    ]
    calibration_table: list[dict[str, Any]] = []
    for bname, pred in buckets:
        subset = [r for r in custom_rows if pred(r["confidence"])]
        if subset:
            avg_c = sum(r["confidence"] for r in subset) / len(subset)
            obs_acc = sum(1 for r in subset if r["cat_ok"]) / len(subset)
        else:
            avg_c = 0.0
            obs_acc = 0.0
        calibration_table.append(
            {
                "bucket": bname,
                "count": len(subset),
                "mean_confidence": round(avg_c, 2),
                "observed_accuracy": round(obs_acc, 2),
            }
        )

    return {
        "num_seeds": num_seeds,
        "category_accuracy": round(cat_acc, 3),
        "component_accuracy": round(comp_acc, 3),
        "mean_onset_error_min": round(mean_onset_err, 2),
        "calibration_table": calibration_table,
        "healthy_windows_tested": healthy_seeds,
        "healthy_false_positives": healthy_false_positives,
        "false_positive_rate": round(healthy_false_positives / max(1, healthy_seeds), 3),
        "rows": custom_rows,
    }


def evaluate_all(
    report_path: Path = PROJECT_ROOT / "eval" / "report.md",
    force_offline: bool = False,
    include_robustness: bool = True,
) -> list[dict[str, Any]]:
    """Run 6 fixed scenarios (Offline + LLM if key), optional 20-seed robustness + healthy control."""
    offline_rows = _eval_single_mode("offline")

    has_key = bool(get_anthropic_api_key()) and not force_offline
    if has_key:
        llm_rows = _eval_single_mode("llm")
    else:
        llm_rows = [
            {"scenario_id": r["scenario_id"], "name": r["name"], "status": "not run (no ANTHROPIC_API_KEY)"}
            for r in offline_rows
        ]

    header = (
        f"{'ID':<3} {'Scenario':<30} {'CatOK':<6} {'CompOK':<7} {'dt(m)':<7} "
        f"{'EvRel':<6} {'Calls':<6} {'Conf':<13} {'Time(s)':<8} {'PASS'}"
    )
    print(header)
    print("-" * len(header))
    for r in offline_rows:
        print(
            f"{r['scenario_id']:<3} {r['name']:<30} {str(r['category_ok']):<6} "
            f"{str(r['component_ok']):<7} {r['time_diff_min']:<7.1f} {r['evidence_relevance']:<6.2f} "
            f"{r['tool_calls']:<6} {r['confidence']:.2f} ({r['confidence_label']:<6}) "
            f"{r['runtime_sec']:<8.2f} {r['pass']}"
        )

    passed = sum(1 for r in offline_rows if r["pass"])
    print(f"\nOffline Passed {passed}/{len(offline_rows)} scenarios.")
    if not has_key:
        print("LLM Mode: not run (no ANTHROPIC_API_KEY configured).")

    robust_summary: dict[str, Any] | None = None
    if include_robustness:
        robust_summary = evaluate_robustness(num_seeds=20, healthy_seeds=5)
        print(
            f"20-Seed Custom Robustness: cat_acc={robust_summary['category_accuracy']*100:.1f}%, "
            f"comp_acc={robust_summary['component_accuracy']*100:.1f}%, "
            f"mean_onset_err={robust_summary['mean_onset_error_min']:.1f}m, "
            f"healthy_FP={robust_summary['healthy_false_positives']}/{robust_summary['healthy_windows_tested']}"
        )

    report_path.parent.mkdir(parents=True, exist_ok=True)
    md_lines = [
        "# PulseRCA Evaluation Report",
        "",
        f"- **Offline Passed:** {passed}/{len(offline_rows)}",
        f"- **LLM Mode Status:** {'Executed' if has_key else 'Not run (no ANTHROPIC_API_KEY configured)'}",
        "",
        "## Offline vs. LLM Mode Comparison (Measured Results)",
        "",
        "| ID | Scenario | Mode | Cat OK | Comp OK | Onset Δ (m) | EvRel | Calls | Confidence | Tokens | Cost (USD) | Runtime (s) | Pass |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for off, llm in zip(offline_rows, llm_rows):
        md_lines.append(
            f"| {off['scenario_id']} | {off['name']} | `offline` | "
            f"{'PASS' if off['category_ok'] else 'FAIL'} | {'PASS' if off['component_ok'] else 'FAIL'} | "
            f"{off['time_diff_min']} | {off['evidence_relevance']:.2f} | {off['tool_calls']} | "
            f"{off['confidence']:.2f} ({off['confidence_label']}) | 0 | $0.0000 | {off['runtime_sec']:.2f} | "
            f"**{'PASS' if off['pass'] else 'FAIL'}** |"
        )
        if llm["status"] == "ran":
            md_lines.append(
                f"| {llm['scenario_id']} | {llm['name']} | `llm` | "
                f"{'PASS' if llm['category_ok'] else 'FAIL'} | {'PASS' if llm['component_ok'] else 'FAIL'} | "
                f"{llm['time_diff_min']} | {llm['evidence_relevance']:.2f} | {llm['tool_calls']} | "
                f"{llm['confidence']:.2f} ({llm['confidence_label']}) | {llm['tokens']} | ${llm['cost_usd']:.4f} | {llm['runtime_sec']:.2f} | "
                f"**{'PASS' if llm['pass'] else 'FAIL'}** |"
            )
        else:
            md_lines.append(
                f"| {llm['scenario_id']} | {llm['name']} | `llm` | not run | not run | not run | not run | not run | not run | not run | not run | not run | *not run (no key)* |"
            )

    if robust_summary is not None:
        md_lines.extend(
            [
                "",
                "## 20-Seed Unseen Incident Robustness & Healthy Negative Control",
                "",
                f"- **Random Seeds Evaluated:** `{robust_summary['num_seeds']}`",
                f"- **Category Accuracy:** `{robust_summary['category_accuracy']*100:.1f}%`",
                f"- **Component Accuracy:** `{robust_summary['component_accuracy']*100:.1f}%`",
                f"- **Mean Onset Error:** `{robust_summary['mean_onset_error_min']:.2f} min`",
                f"- **Healthy-Window Negative Control:** `{robust_summary['healthy_false_positives']}/{robust_summary['healthy_windows_tested']}` false positives (`FPR={robust_summary['false_positive_rate']*100:.1f}%`)",
                "",
                "### Confidence Calibration / Reliability Table",
                "",
                "| Confidence Bucket | Count | Mean Confidence | Observed Category Accuracy |",
                "|---|---|---|---|",
            ]
        )
        for b in robust_summary["calibration_table"]:
            md_lines.append(
                f"| {b['bucket']} | {b['count']} | {b['mean_confidence']:.2f} | {b['observed_accuracy']*100:.1f}% |"
            )

    md_lines.append("")
    report_path.write_text("\n".join(md_lines), encoding="utf-8")
    return offline_rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PulseRCA evaluation.")
    parser.add_argument("--offline", action="store_true", help="Force offline mode only.")
    parser.add_argument("--skip-robustness", action="store_true", help="Skip 20-seed robustness sweep.")
    args = parser.parse_args()
    rows = evaluate_all(force_offline=args.offline, include_robustness=not args.skip_robustness)
    passed = sum(1 for r in rows if r["pass"])
    return 0 if passed >= 5 else 1


if __name__ == "__main__":
    sys.exit(main())
