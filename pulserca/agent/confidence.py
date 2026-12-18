"""Transparent rubric-based confidence calculation for Stage C."""

from __future__ import annotations

from pulserca.models import EvidenceItem, Hypothesis, RubricBreakdown


def compute_confidence(
    evidence_items: list[EvidenceItem],
    hypotheses: list[Hypothesis],
    temporal_aligned: bool,
    mechanism_explained: bool,
    llm_confidence: float | None = None,
) -> tuple[float, str, RubricBreakdown]:
    """Compute transparent rubric confidence in [0.0, 1.0].

    LLM self-reported confidence can only lower the rubric score, never raise it.
    If any plausible competing alternative remains unrefuted ('open' or additional
    'supported'), confidence is capped at <= 0.60.
    """
    supporting = [e for e in evidence_items if e.relation == "supports"]
    contradicting = [e for e in evidence_items if e.relation == "contradicts"]

    # Classify independent evidence modalities from source prefixes
    modalities: set[str] = set()
    for item in supporting:
        src = item.source.lower()
        if src.startswith("metrics_timeseries") or src.startswith("baseline_comparison") or src.startswith("sqlite:"):
            modalities.add("metrics")
        elif src.startswith("logs:"):
            modalities.add("logs")
        elif src.startswith("change_events") or src.startswith("schema_history"):
            modalities.add("changes_or_schema")
        elif src.startswith("job_runs"):
            modalities.add("job_runs")
        elif src.startswith("lineage:"):
            modalities.add("lineage")

    # 1. Independent corroborating sources (max 0.35)
    core_modalities = len(modalities & {"metrics", "logs", "changes_or_schema", "job_runs"})
    if core_modalities >= 3:
        sources_score = 0.35
    elif core_modalities == 2:
        sources_score = 0.24
    elif core_modalities == 1:
        sources_score = 0.10
    else:
        sources_score = 0.0

    # 2. Temporal alignment: cause precedes effect within lookback window (max 0.25)
    temporal_score = 0.25 if temporal_aligned else 0.05

    # 3. Alternatives refuted (max 0.20)
    refuted_count = sum(1 for h in hypotheses if h.status == "refuted")
    total_alt = max(1, len(hypotheses) - 1)
    refuted_ratio = min(1.0, refuted_count / total_alt)
    alternatives_score = round(0.20 * refuted_ratio, 3)

    # 4. Mechanism explained clearly (max 0.20)
    mechanism_score = 0.20 if mechanism_explained else 0.05

    # Penalties
    # Unexplained contradictory evidence on the winning hypothesis
    contradiction_penalty = min(0.30, 0.10 * len(contradicting))

    # Single-source penalty
    single_source_penalty = 0.20 if core_modalities <= 1 else 0.0

    # Competing unrefuted hypotheses ('open' hypotheses or >1 'supported')
    supported_hyps = [h for h in hypotheses if h.status == "supported"]
    open_hyps = [h for h in hypotheses if h.status == "open"]
    competing_unrefuted = len(open_hyps) + max(0, len(supported_hyps) - 1)
    competing_penalty = min(0.35, 0.14 * competing_unrefuted)

    raw_score = (
        sources_score
        + temporal_score
        + alternatives_score
        + mechanism_score
        - contradiction_penalty
        - single_source_penalty
        - competing_penalty
    )
    raw_score = max(0.05, min(1.0, round(raw_score, 3)))

    final_score = raw_score
    capped = False
    if competing_unrefuted > 0 and final_score > 0.60:
        final_score = 0.60
        capped = True

    if llm_confidence is not None:
        clamped_llm = max(0.0, min(1.0, float(llm_confidence)))
        if clamped_llm < final_score:
            final_score = round(clamped_llm, 3)

    final_score = round(max(0.05, min(1.0, final_score)), 3)

    if final_score >= 0.75:
        label = "High"
    elif final_score >= 0.55:
        label = "Medium"
    else:
        label = "Low"

    rationale = (
        f"Rubric={raw_score:.2f} (sources={sources_score:.2f} [{core_modalities} modalities], "
        f"temporal={temporal_score:.2f}, refuted={alternatives_score:.2f} [{refuted_count}/{total_alt}], "
        f"mechanism={mechanism_score:.2f}; penalties: contradictions=-{contradiction_penalty:.2f}, "
        f"single_source=-{single_source_penalty:.2f}, competing_unrefuted=-{competing_penalty:.2f})"
        + ("; capped at 0.60 due to unrefuted alternative(s)" if capped else "")
        + (
            f"; bounded by LLM confidence ({llm_confidence:.2f})"
            if llm_confidence is not None and llm_confidence < raw_score
            else ""
        )
        + f" -> {final_score:.2f} ({label})."
    )

    breakdown = RubricBreakdown(
        independent_sources_score=round(sources_score, 3),
        temporal_alignment_score=round(temporal_score, 3),
        alternatives_refuted_score=round(alternatives_score, 3),
        mechanism_explained_score=round(mechanism_score, 3),
        contradiction_penalty=round(contradiction_penalty, 3),
        single_source_penalty=round(single_source_penalty, 3),
        competing_hypotheses_penalty=round(competing_penalty, 3),
        raw_rubric_score=raw_score,
        llm_confidence=round(llm_confidence, 3) if llm_confidence is not None else None,
        capped_by_unrefuted_alternative=capped,
        final_confidence=final_score,
        rationale=rationale,
    )
    return final_score, label, breakdown
