"""Human Approval Gate state machine and read-only handoff emitter."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from pulserca.config import APPROVALS_DIR, HANDOFF_DIR
from pulserca.models import (
    Diagnosis,
    GateStateLiteral,
    GateTransition,
    HumanDecisionRecord,
    RemediationPlan,
)


class GateState(str, Enum):
    DETECTED = "DETECTED"
    INVESTIGATED = "INVESTIGATED"
    DIAGNOSED = "DIAGNOSED"
    RECOMMENDED = "RECOMMENDED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    NEEDS_MORE_INVESTIGATION = "NEEDS_MORE_INVESTIGATION"
    EXPIRED = "EXPIRED"


ALLOWED_TRANSITIONS: dict[GateState, set[GateState]] = {
    GateState.DETECTED: {GateState.INVESTIGATED},
    GateState.INVESTIGATED: {GateState.DIAGNOSED},
    GateState.DIAGNOSED: {GateState.RECOMMENDED},
    GateState.RECOMMENDED: {GateState.AWAITING_APPROVAL},
    GateState.AWAITING_APPROVAL: {
        GateState.APPROVED,
        GateState.REJECTED,
        GateState.NEEDS_MORE_INVESTIGATION,
        GateState.EXPIRED,
    },
    GateState.APPROVED: set(),
    GateState.REJECTED: set(),
    GateState.NEEDS_MORE_INVESTIGATION: {GateState.INVESTIGATED, GateState.EXPIRED},
    GateState.EXPIRED: set(),
}


class InvalidStateTransitionError(ValueError):
    """Raised when attempting an illegal ApprovalGate transition."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ApprovalGateMachine:
    """Explicit state machine enforcing that automated pipeline stops at AWAITING_APPROVAL."""

    def __init__(self, incident_id: str, initial_state: GateState = GateState.DETECTED) -> None:
        self.incident_id = incident_id
        self.state: GateState = initial_state
        self.history: list[GateTransition] = [
            GateTransition(
                from_state=None,
                to_state=initial_state.value,  # type: ignore[arg-type]
                timestamp=_utc_now_iso(),
                actor="pulserca.detector",
                note="Incident detected in Stage A.",
            )
        ]

    def transition(self, to_state: GateState, actor: str = "pulserca.orchestrator", note: str = "") -> GateState:
        allowed = ALLOWED_TRANSITIONS.get(self.state, set())
        if to_state not in allowed:
            raise InvalidStateTransitionError(
                f"Invalid approval gate transition: {self.state.value} -> {to_state.value} "
                f"(allowed: {sorted(s.value for s in allowed)})"
            )
        prev = self.state
        self.state = to_state
        self.history.append(
            GateTransition(
                from_state=prev.value,  # type: ignore[arg-type]
                to_state=to_state.value,  # type: ignore[arg-type]
                timestamp=_utc_now_iso(),
                actor=actor,
                note=note,
            )
        )
        return self.state


def _render_handoff_markdown(
    incident_id: str,
    approver: str,
    timestamp: str,
    comment: str,
    per_action_decisions: dict[str, str],
    diagnosis: Diagnosis | None,
    plan: RemediationPlan | None,
) -> str:
    lines = [
        f"# Change Management Handoff Ticket: {incident_id}",
        "",
        "> **EXECUTION NOTICE:** PulseRCA is strictly read-only. Approval authorizes a human operator or external change-management system to execute the approved steps below. PulseRCA has executed **0** changes.",
        "",
        "## Approval Metadata",
        f"- **Incident ID:** `{incident_id}`",
        f"- **Gate Decision:** `APPROVED`",
        f"- **Approver:** `{approver}`",
        f"- **Approved At (UTC):** `{timestamp}`",
        f"- **Approver Comment:** {comment or 'None'}",
        "",
    ]

    if diagnosis is not None:
        lines.extend(
            [
                "## Diagnosis Summary",
                f"- **Category:** `{diagnosis.category}`",
                f"- **Root-Cause Component:** `{diagnosis.where_component}`",
                f"- **Confidence:** `{diagnosis.confidence:.2f} ({diagnosis.confidence_label})`",
                f"- **Root Cause:** {diagnosis.root_cause}",
                "",
            ]
        )

    if plan is not None:
        lines.append("## Approved Changes, Risks, Validation & Rollback")
        for act in plan.actions:
            act_dec = per_action_decisions.get(act.id, "APPROVED")
            lines.extend(
                [
                    f"### {act.id} ({act.type}) — Decision: `{act_dec}`",
                    f"- **Title:** {act.title}",
                    f"- **What to Change:** {act.description}",
                    f"- **Owner / Effort:** `{act.suggested_owner}` ({act.estimated_effort})",
                    f"- **Risk:** **{act.risk_level}** — {act.risk_rationale}",
                    f"- **Impact / Blast Radius:** {', '.join(act.impact.downstream_blast_radius) or 'Isolated'} | Downtime: {act.impact.estimated_downtime}",
                    f"- **Validation:** `{act.validation_approach.component}.{act.validation_approach.metric}` -> {act.validation_approach.success_threshold} (window: {act.validation_approach.observation_window}, verifier: `{act.validation_approach.verifier_role}`)",
                    f"- **Rollback Plan (Max {act.rollback_plan.max_time_to_rollback}, Maker: `{act.rollback_plan.decision_maker}`):** {'; '.join(act.rollback_plan.steps)}",
                    "",
                ]
            )
    else:
        lines.extend(
            [
                "## Per-Action Decisions",
                "```json",
                json.dumps(per_action_decisions, indent=2),
                "```",
                "",
            ]
        )

    return "\n".join(lines)


def record_decision(
    incident_id: str,
    decision: str,
    approver: str,
    comment: str = "",
    per_action_decisions: dict[str, str] | None = None,
    approvals_dir: Path = APPROVALS_DIR,
    handoff_dir: Path = HANDOFF_DIR,
    diagnosis: Diagnosis | None = None,
    plan: RemediationPlan | None = None,
    gate: ApprovalGateMachine | None = None,
) -> HumanDecisionRecord:
    """Record a human approval decision and emit a handoff ticket on APPROVED (executes nothing)."""
    dec_upper = decision.strip().upper()
    valid_decisions = {"APPROVED", "REJECTED", "NEEDS_MORE_INVESTIGATION", "EXPIRED"}
    if dec_upper not in valid_decisions:
        raise ValueError(f"Invalid decision '{decision}'. Must be one of {sorted(valid_decisions)}.")
    if not approver or not approver.strip():
        raise ValueError("Approver name/handle is required.")

    target_state = GateState(dec_upper)
    if gate is None:
        gate = ApprovalGateMachine(incident_id=incident_id, initial_state=GateState.AWAITING_APPROVAL)
    gate.transition(target_state, actor=approver.strip(), note=comment)

    ts = _utc_now_iso()
    per_action = dict(per_action_decisions or {})
    handoff_path_str: str | None = None

    if target_state == GateState.APPROVED:
        handoff_dir.mkdir(parents=True, exist_ok=True)
        handoff_file = handoff_dir / f"{incident_id}_handoff.md"
        handoff_file.write_text(
            _render_handoff_markdown(
                incident_id=incident_id,
                approver=approver.strip(),
                timestamp=ts,
                comment=comment,
                per_action_decisions=per_action,
                diagnosis=diagnosis,
                plan=plan,
            ),
            encoding="utf-8",
        )
        handoff_path_str = str(handoff_file)

    record = HumanDecisionRecord(
        incident_id=incident_id,
        decision=dec_upper,  # type: ignore[arg-type]
        approver=approver.strip(),
        timestamp=ts,
        comment=comment,
        per_action_decisions=per_action,
        handoff_path=handoff_path_str,
        gate_history=gate.history,
        writes_to_platform=0,
    )

    approvals_dir.mkdir(parents=True, exist_ok=True)
    decision_file = approvals_dir / f"{incident_id}.json"
    decision_file.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    return record
