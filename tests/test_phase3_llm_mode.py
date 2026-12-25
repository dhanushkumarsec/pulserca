"""Phase 3 tests: Claude LLM tool-use mode, citation re-prompting, budgets, and safe fallback."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pulserca.agent.detector import detect_incident
from pulserca.agent.diagnoser import build_diagnosis
from pulserca.agent.investigator import run_investigation
from pulserca.config import get_scenario_paths
from pulserca.tools.gateway import ReadOnlyGateway


def _fake_block(btype: str, **kwargs):
    return SimpleNamespace(type=btype, **kwargs)


def _fake_response(blocks, in_tok: int = 120, out_tok: int = 60):
    return SimpleNamespace(
        content=blocks,
        usage=SimpleNamespace(input_tokens=in_tok, output_tokens=out_tok),
    )


def test_claude_tool_use_loop_with_citation_repair_and_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = get_scenario_paths(2)
    inc = detect_incident(paths.db_path, scenario_id=2)
    assert inc is not None

    valid_json_no_citations = json.dumps(
        {
            "hypotheses": [
                {"id": "H1", "category": "schema_drift", "statement": "s", "target_component": "source_api", "evidence_for": [], "evidence_against": ["E1"], "status": "refuted", "confidence_notes": "n"},
                {"id": "H2", "category": "code_deploy_config", "statement": "deploy fanout", "target_component": "transform_orders", "evidence_for": ["E1", "E2"], "evidence_against": [], "status": "supported", "confidence_notes": "ok"},
                {"id": "H3", "category": "infra_resource", "statement": "cpu", "target_component": "warehouse", "evidence_for": [], "evidence_against": ["E1"], "status": "refuted", "confidence_notes": "n"},
            ],
            "summary": "Deploy broke fct_orders without citations.",
            "root_cause": "Deploy v2.4.1 introduced fanout.",
            "category": "code_deploy_config",
            "where_component": "transform_orders",
            "why": "Deploy caused join fanout.",
            "llm_confidence": 0.99,
            "unknowns": [],
            "recommended_actions": ["Rollback v2.4.1"],
        }
    )
    valid_json_with_citations = json.dumps(
        {
            "hypotheses": [
                {"id": "H1", "category": "schema_drift", "statement": "s", "target_component": "source_api", "evidence_for": [], "evidence_against": ["E1"], "status": "refuted", "confidence_notes": "n"},
                {"id": "H2", "category": "code_deploy_config", "statement": "deploy fanout", "target_component": "transform_orders", "evidence_for": ["E1", "E2", "E3"], "evidence_against": [], "status": "supported", "confidence_notes": "ok"},
                {"id": "H3", "category": "infra_resource", "statement": "cpu", "target_component": "warehouse", "evidence_for": [], "evidence_against": ["E1"], "status": "refuted", "confidence_notes": "n"},
            ],
            "summary": "Deploy v2.4.1 caused duplicate_rate spike [E1], [E2].",
            "root_cause": "transform_orders v2.4.1 join fan-out [E1], [E2], [E3].",
            "category": "code_deploy_config",
            "where_component": "transform_orders",
            "why": "At 08:11Z deploy [E1] caused fanout [E2] and duplicate spike [E3].",
            "llm_confidence": 0.99,
            "unknowns": [],
            "recommended_actions": ["Rollback v2.4.1"],
        }
    )

    calls = {"n": 0}

    class FakeMessages:
        def create(self, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return _fake_response([_fake_block("tool_use", id="tu1", name="list_changes", input={"start": "2026-12-17T08:00:00Z", "end": "2026-12-18T11:00:00Z"})])
            if calls["n"] == 2:
                return _fake_response([_fake_block("tool_use", id="tu2", name="get_job_runs", input={"job": "transform_orders", "start": "2026-12-18T07:30:00Z", "end": "2026-12-18T11:00:00Z"})])
            if calls["n"] == 3:
                return _fake_response([_fake_block("tool_use", id="tu3", name="search_logs", input={"component": "fct_orders", "query": "", "start": "2026-12-18T08:00:00Z", "end": "2026-12-18T11:00:00Z"})])
            if calls["n"] == 4:
                # Missing citations -> should trigger repair re-prompt!
                return _fake_response([_fake_block("text", text=valid_json_no_citations)])
            return _fake_response([_fake_block("text", text=valid_json_with_citations)])

    class FakeAnthropic:
        def __init__(self, **kwargs):
            self.messages = FakeMessages()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real-test-key-123456")
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=FakeAnthropic))

    with ReadOnlyGateway(paths.db_path, paths.logs_dir, audit_path=tmp_path / "audit.jsonl") as gw:
        inv = run_investigation(inc, gw, mode="auto")

    assert inv.mode == "llm"
    assert calls["n"] == 5  # 3 tools + 1 uncited rejection + 1 repaired output
    assert inv.tokens_in == 600
    assert inv.tokens_out == 300
    assert inv.cost_usd > 0.0
    diag = build_diagnosis(inv)
    assert diag.confidence <= 1.0


def test_llm_api_error_or_budget_exceed_falls_back_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = get_scenario_paths(2)
    inc = detect_incident(paths.db_path, scenario_id=2)
    assert inc is not None

    class FailingMessages:
        def create(self, **kwargs):
            raise TimeoutError("Simulated Anthropic API timeout")

    class FailingAnthropic:
        def __init__(self, **kwargs):
            self.messages = FailingMessages()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real-test-key-123456")
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=FailingAnthropic))

    with ReadOnlyGateway(paths.db_path, paths.logs_dir, audit_path=tmp_path / "audit.jsonl") as gw:
        inv = run_investigation(inc, gw, mode="auto")

    assert inv.mode == "offline"
    assert inv.fallback_reason is not None and "TimeoutError" in inv.fallback_reason
    diag = build_diagnosis(inv)
    assert diag.category == "code_deploy_config"
