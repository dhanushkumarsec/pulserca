"""Phase 1 tests: Stage D RemediationRecommender and ApprovalGate state machine."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pulserca.agent.approval_gate import (
    ApprovalGateMachine,
    GateState,
    InvalidStateTransitionError,
    record_decision,
)
from pulserca.agent.orchestrator import run_pulserca
from pulserca.agent.recommender import ACTION_CATALOG
from pulserca.config import get_scenario_paths
from pulserca.models import ActionImpact, RemediationAction, RollbackPlan, ValidationApproach


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def test_fixed_catalog_rejects_invented_action_type() -> None:
    assert len(ACTION_CATALOG) == 10
    with pytest.raises(ValidationError):
        RemediationAction(
            id="ACT-999",
            rank=1,
            title="Invented action",
            description="Should fail [E1]",
            type="drop_production_database",  # type: ignore[arg-type]
            risk_level="High",
            risk_rationale="invalid",
            impact=ActionImpact(
                affected_assets=["x"],
                downstream_blast_radius=["y"],
                expected_business_effect="none",
                estimated_downtime="0m",
            ),
            preconditions=[],
            validation_approach=ValidationApproach(
                metric="m",
                component="c",
                baseline_value=1.0,
                success_threshold="t",
                observation_window="15m",
                verifier_role="oncall",
            ),
            rollback_plan=RollbackPlan(
                steps=["undo"],
                trigger_conditions=["fail"],
                decision_maker="oncall",
                max_time_to_rollback="10m",
            ),
            estimated_effort="10m",
            suggested_owner="oncall",
            supporting_evidence_ids=["E1"],
            confidence=0.5,
        )


def test_approval_gate_state_machine_and_handoff(tmp_path: Path) -> None:
    gate = ApprovalGateMachine("INC-TEST-1")
    assert gate.state == GateState.DETECTED

    with pytest.raises(InvalidStateTransitionError):
        gate.transition(GateState.APPROVED)

    gate.transition(GateState.INVESTIGATED)
    with pytest.raises(InvalidStateTransitionError):
        gate.transition(GateState.AWAITING_APPROVAL)

    gate.transition(GateState.DIAGNOSED)
    gate.transition(GateState.RECOMMENDED)
    gate.transition(GateState.AWAITING_APPROVAL)

    approvals_dir = tmp_path / "approvals"
    handoff_dir = tmp_path / "handoff"
    rec = record_decision(
        incident_id="INC-TEST-1",
        decision="APPROVED",
        approver="dhanush",
        comment="Proceed with rollback via change management.",
        per_action_decisions={"ACT-001": "APPROVED"},
        approvals_dir=approvals_dir,
        handoff_dir=handoff_dir,
        gate=gate,
    )
    assert rec.writes_to_platform == 0
    assert gate.state == GateState.APPROVED
    assert (approvals_dir / "INC-TEST-1.json").exists()
    assert (handoff_dir / "INC-TEST-1_handoff.md").exists()
    handoff_txt = (handoff_dir / "INC-TEST-1_handoff.md").read_text(encoding="utf-8")
    assert "PulseRCA has executed **0** changes" in handoff_txt


def test_stage_d_all_six_scenarios_and_low_conf_rule(tmp_path: Path) -> None:
    for sid in range(1, 7):
        paths = get_scenario_paths(sid)
        before_hash = _sha256(paths.db_path)

        res = run_pulserca(
            scenario_id=sid,
            audit_path=tmp_path / "audit.jsonl",
            reports_dir=tmp_path / "reports",
            force_offline=True,
        )
        assert res.gate.state == GateState.AWAITING_APPROVAL
        assert res.db_sha256_before == before_hash
        assert res.db_sha256_after == before_hash
        assert len(res.remediation_plan.actions) >= 1

        valid_eids = {e.evidence_id for e in res.investigation.evidence}
        for act in res.remediation_plan.actions:
            assert act.type in ACTION_CATALOG
            assert act.confidence <= res.diagnosis.confidence
            assert len(act.preconditions) >= 1
            assert set(act.supporting_evidence_ids).issubset(valid_eids)
            assert act.validation_approach.success_threshold
            assert len(act.rollback_plan.steps) >= 1

        if sid == 6:
            assert res.remediation_plan.no_corrective_action_reason is not None
            assert all(
                act.type in {"monitor_only", "gather_more_evidence"}
                for act in res.remediation_plan.actions
            )

        # Post-approval writes nothing to platform DB
        dec = record_decision(
            incident_id=res.diagnosis.incident_id,
            decision="APPROVED",
            approver="oncall-lead",
            comment="Approved for manual change ticket.",
            per_action_decisions={a.id: "APPROVED" for a in res.remediation_plan.actions},
            approvals_dir=tmp_path / "approvals",
            handoff_dir=tmp_path / "handoff",
            diagnosis=res.diagnosis,
            plan=res.remediation_plan,
            gate=res.gate,
        )
        assert dec.writes_to_platform == 0
        assert _sha256(paths.db_path) == before_hash
