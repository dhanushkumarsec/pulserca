"""End-to-end tests for Stage B investigator, Stage C diagnoser, confidence rubric, and citations."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from pulserca.agent.confidence import compute_confidence
from pulserca.agent.diagnoser import UncitedClaimError, validate_citations
from pulserca.agent.orchestrator import run_pulserca
from pulserca.config import get_scenario_paths
from pulserca.models import EvidenceItem, Hypothesis


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def test_confidence_rubric_llm_cannot_raise_and_caps_unrefuted() -> None:
    evidence = [
        EvidenceItem(evidence_id="E1", source="baseline_comparison:x.y", finding="z=10", relation="supports"),
        EvidenceItem(evidence_id="E2", source="logs:x", finding="error", relation="supports"),
        EvidenceItem(evidence_id="E3", source="change_events:all", finding="deploy", relation="supports"),
    ]
    hyps_all_refuted = [
        Hypothesis(id="H1", category="code_deploy_config", statement="a", target_component="x", status="supported"),
        Hypothesis(id="H2", category="upstream_data", statement="b", target_component="y", status="refuted"),
        Hypothesis(id="H3", category="infra_resource", statement="c", target_component="z", status="refuted"),
    ]
    score_high, label_high, _ = compute_confidence(
        evidence, hyps_all_refuted, temporal_aligned=True, mechanism_explained=True, llm_confidence=1.0
    )
    assert label_high == "High"
    assert score_high >= 0.90

    # LLM can lower score, never raise it
    score_lowered, _, _ = compute_confidence(
        evidence, hyps_all_refuted, temporal_aligned=True, mechanism_explained=True, llm_confidence=0.40
    )
    assert score_lowered == 0.40

    # Unrefuted competing alternative caps score at <= 0.60
    hyps_open = [
        Hypothesis(id="H1", category="code_deploy_config", statement="a", target_component="x", status="supported"),
        Hypothesis(id="H2", category="upstream_data", statement="b", target_component="y", status="open"),
        Hypothesis(id="H3", category="infra_resource", statement="c", target_component="z", status="refuted"),
    ]
    score_capped, _, bd = compute_confidence(
        evidence, hyps_open, temporal_aligned=True, mechanism_explained=True, llm_confidence=0.99
    )
    assert score_capped <= 0.60
    assert bd.capped_by_unrefuted_alternative is True


def test_full_pipeline_all_six_scenarios_and_db_unchanged(tmp_path: Path) -> None:
    expected_categories = {
        1: "schema_drift",
        2: "code_deploy_config",
        3: "kafka_skew",
        4: "upstream_data",
        5: "infra_resource",
        6: "ambiguous",
    }

    for sid in range(1, 7):
        paths = get_scenario_paths(sid)
        before_hash = _sha256(paths.db_path)

        res = run_pulserca(
            scenario_id=sid,
            audit_path=tmp_path / "audit.jsonl",
            reports_dir=tmp_path / "reports",
            force_offline=True,
        )

        # DB checksum provably unchanged
        assert _sha256(paths.db_path) == before_hash

        # Hypotheses & citations checks
        assert len(res.investigation.hypotheses) >= 3
        assert res.diagnosis.category == expected_categories[sid]
        assert res.markdown_report_path.exists()
        assert res.json_report_path.exists()
        validate_citations(res.diagnosis, {e.evidence_id for e in res.investigation.evidence})

        if sid == 6:
            assert res.diagnosis.confidence_label == "Low"
            assert len(res.diagnosis.ranked_hypotheses) >= 2
        else:
            assert res.diagnosis.confidence_label == "High"


def test_citation_validator_rejects_uncited_or_fake_id(tmp_path: Path) -> None:
    res = run_pulserca(
        scenario_id=2,
        audit_path=tmp_path / "audit.jsonl",
        reports_dir=tmp_path / "reports",
        force_offline=True,
    )
    bad_diag = res.diagnosis.model_copy(update={"root_cause": "Deploy broke things with no citation."})
    with pytest.raises(UncitedClaimError):
        validate_citations(bad_diag, {e.evidence_id for e in res.investigation.evidence})

    fake_diag = res.diagnosis.model_copy(update={"summary": "Broken [E999]."})
    with pytest.raises(UncitedClaimError):
        validate_citations(fake_diag, {e.evidence_id for e in res.investigation.evidence})
