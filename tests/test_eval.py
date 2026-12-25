"""Tests for evaluation harness and UI helpers."""

from __future__ import annotations

import json
from pathlib import Path

from pulserca.eval.generate_traces import generate_all_traces_and_packages
from eval.run_eval import evaluate_all
from ui.app import _build_lineage_dot, _read_audit_stats


def test_eval_passes_all_scenarios(tmp_path: Path) -> None:
    report_path = tmp_path / "eval_report.md"
    rows = evaluate_all(report_path=report_path, force_offline=True, include_robustness=False)
    assert len(rows) == 6
    passed = sum(1 for r in rows if r["pass"])
    assert passed >= 5
    assert report_path.exists()
    # Scenario 6 specifically Low confidence
    s6 = next(r for r in rows if r["scenario_id"] == 6)
    assert s6["confidence_label"] == "Low"


def test_ui_helpers_and_audit_stats(tmp_path: Path) -> None:
    dot = _build_lineage_dot(
        ["source_api", "orders_raw", "ingest_orders", "stg_orders"],
        where_comp="source_api",
        primary_comp="stg_orders",
        blast_radius=["orders_raw", "ingest_orders", "stg_orders"],
    )
    assert "digraph G" in dot
    assert "ROOT CAUSE" in dot

    stats = _read_audit_stats(tmp_path / "nonexistent.jsonl")
    assert stats["writes_performed"] == 0


def test_traces_and_approval_packages_generation(tmp_path: Path) -> None:
    traces_dir = tmp_path / "traces"
    approval_dir = tmp_path / "approval_packages"
    results = generate_all_traces_and_packages(
        traces_dir=traces_dir, approval_dir=approval_dir, force_offline=True
    )
    assert len(results) == 6
    for sid in range(1, 7):
        assert (traces_dir / f"scenario_{sid}_trace.md").exists()
        assert (traces_dir / f"scenario_{sid}_trace.json").exists()
        audit_file = traces_dir / f"scenario_{sid}_audit.jsonl"
        assert audit_file.exists()
        entries = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(entries) > 0
        assert all(e["writes_performed"] == 0 and e["read_only"] is True for e in entries)
        pkg = approval_dir / f"INC-S{sid}.md"
        assert pkg.exists()
        assert "[ ] Approve" in pkg.read_text(encoding="utf-8")
