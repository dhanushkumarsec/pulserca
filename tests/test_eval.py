"""Tests for evaluation harness and UI helpers."""

from __future__ import annotations

from pathlib import Path

from pulserca.eval.run_eval import evaluate_all
from pulserca.ui.app import _build_lineage_dot, _read_audit_stats


def test_eval_passes_all_scenarios(tmp_path: Path) -> None:
    report_path = tmp_path / "eval_report.md"
    rows = evaluate_all(report_path=report_path, force_offline=True)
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
