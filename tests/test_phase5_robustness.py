"""Phase 5 tests: custom unseen anomaly generator, 20-seed robustness, and healthy negative control."""

from __future__ import annotations

from pathlib import Path

from eval.run_eval import evaluate_robustness
from pulserca.agent.approval_gate import GateState
from pulserca.agent.detector import detect_incident
from pulserca.agent.orchestrator import run_pulserca
from pulserca.platform_sim.custom import generate_custom_incident, generate_healthy_platform


def test_custom_anomaly_generator_is_deterministic_and_general(tmp_path: Path) -> None:
    db1, logs1, gt1 = generate_custom_incident(tmp_path / "c1", seed=123, forced_category="schema_drift")
    db2, logs2, gt2 = generate_custom_incident(tmp_path / "c2", seed=123, forced_category="schema_drift")
    assert gt1 == gt2

    res = run_pulserca(
        scenario_id=None,
        db_path=db1,
        logs_dir=logs1,
        audit_path=tmp_path / "audit.jsonl",
        reports_dir=tmp_path / "reports",
        force_offline=True,
    )
    assert res.diagnosis.category == "schema_drift"
    assert res.gate.state == GateState.AWAITING_APPROVAL


def test_healthy_window_has_zero_false_positives(tmp_path: Path) -> None:
    for idx, seed in enumerate((901, 902, 903)):
        db_path, _ = generate_healthy_platform(tmp_path / f"healthy_{idx}", seed=seed)
        inc = detect_incident(db_path=db_path, scenario_id=None)
        assert inc is None, f"False positive detected on healthy seed {seed}: {inc}"


def test_twenty_seed_robustness_and_calibration() -> None:
    summary = evaluate_robustness(num_seeds=20, healthy_seeds=3, start_seed=200)
    assert summary["category_accuracy"] >= 0.85
    assert summary["component_accuracy"] >= 0.85
    assert summary["healthy_false_positives"] == 0
    assert len(summary["calibration_table"]) == 3
