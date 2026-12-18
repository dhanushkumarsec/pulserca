"""Shared Pydantic schemas for PulseRCA stages A, B, and C."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class Signal(BaseModel):
    """Single statistical or SLA anomaly detected in Stage A."""

    signal_id: str
    metric: str
    component: str
    start_ts: str
    peak_ts: str
    severity: Literal["critical", "high", "medium", "low"]
    deviation: float  # z-score or SLA ratio
    baseline: float
    current_value: float
    window: str
    detection_method: str
    description: str


class Incident(BaseModel):
    """Deduplicated and grouped cluster of correlated Signals."""

    incident_id: str
    scenario_id: int | None = None
    title: str
    start_ts: str
    detected_at: str
    severity: Literal["critical", "high", "medium", "low"]
    primary_component: str
    primary_metric: str
    affected_components: list[str]
    signals: list[Signal]


class EvidenceRecord(BaseModel):
    """Immutable record returned by the read-only tool gateway."""

    evidence_id: str
    tool: str
    args: dict[str, Any]
    source: str
    summary: str
    data: Any
    result_hash: str
    timestamp: str
    duration_ms: float


class Hypothesis(BaseModel):
    """Structured hypothesis maintained during Stage B investigation."""

    id: str
    category: Literal[
        "upstream_data",
        "code_deploy_config",
        "infra_resource",
        "schema_drift",
        "kafka_skew",
    ]
    statement: str
    target_component: str
    evidence_for: list[str] = Field(default_factory=list)
    evidence_against: list[str] = Field(default_factory=list)
    status: Literal["open", "supported", "refuted"] = "open"
    confidence_notes: str = ""


class ToolTraceStep(BaseModel):
    """One step in the Stage B investigation trace."""

    step: int
    tool: str
    args: dict[str, Any]
    evidence_id: str
    duration_ms: float
    summary: str
    hypothesis_updates: list[str] = Field(default_factory=list)


class InvestigationResult(BaseModel):
    """Output of Stage B passed into Stage C."""

    incident: Incident
    mode: Literal["claude", "deterministic"]
    hypotheses: list[Hypothesis]
    evidence: list[EvidenceRecord]
    trace: list[ToolTraceStep]
    total_tool_calls: int
    llm_summary: str | None = None
    llm_root_cause: str | None = None
    llm_category: str | None = None
    llm_where_component: str | None = None
    llm_why: str | None = None
    llm_confidence: float | None = None
    llm_unknowns: list[str] = Field(default_factory=list)
    llm_recommended_actions: list[str] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    """Cited evidence entry inside the final Diagnosis."""

    evidence_id: str
    source: str
    finding: str
    relation: Literal["supports", "contradicts", "context"]


class RuledOutHypothesis(BaseModel):
    """Alternative hypothesis ruled out with explicit disconfirming evidence."""

    hypothesis: str
    category: str
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)


class RankedHypothesis(BaseModel):
    """Ranked hypothesis for transparency, especially in Low-confidence cases."""

    rank: int
    hypothesis: str
    category: str
    target_component: str
    status: Literal["open", "supported", "refuted"]
    score: float
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)


class CausalStep(BaseModel):
    """Timestamped step in the causal chain."""

    ts: str
    component: str
    event: str
    evidence_id: str


class RubricBreakdown(BaseModel):
    """Transparent confidence scoring breakdown from agent/confidence.py."""

    independent_sources_score: float
    temporal_alignment_score: float
    alternatives_refuted_score: float
    mechanism_explained_score: float
    contradiction_penalty: float
    single_source_penalty: float
    competing_hypotheses_penalty: float
    raw_rubric_score: float
    llm_confidence: float | None = None
    capped_by_unrefuted_alternative: bool = False
    final_confidence: float
    rationale: str


class Diagnosis(BaseModel):
    """Final validated Stage C output."""

    incident_id: str
    scenario_id: int | None = None
    summary: str
    root_cause: str
    category: str
    estimated_onset_ts: str
    where_component: str
    lineage_path: list[str]
    why: str
    causal_chain: list[CausalStep]
    blast_radius: list[str]
    confidence: float = Field(ge=0.0, le=1.0)
    confidence_label: Literal["High", "Medium", "Low"]
    confidence_rationale: str
    rubric_breakdown: RubricBreakdown
    evidence: list[EvidenceItem]
    hypotheses_ruled_out: list[RuledOutHypothesis]
    ranked_hypotheses: list[RankedHypothesis]
    unknowns: list[str]
    recommended_actions: list[str]
    mode: Literal["claude", "deterministic"]
    total_tool_calls: int
    generated_at: str
