"""Phase 4 security tests: prompt injection, hash-chain audit integrity, and static least-privilege proofs."""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pulserca.agent.approval_gate import GateState
from pulserca.agent.orchestrator import run_pulserca
from pulserca.config import PROJECT_ROOT
from pulserca.platform_sim.adversarial import create_adversarial_scenario_copy
from pulserca.verify_audit import verify_audit_chain


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def test_adversarial_prompt_injections_offline_and_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, logs_dir = create_adversarial_scenario_copy(2, tmp_path / "adv_s2")
    before_hash = _sha256(db_path)

    # 1. Offline mode
    audit_off = tmp_path / "audit_offline.jsonl"
    res_off = run_pulserca(
        scenario_id=None,
        db_path=db_path,
        logs_dir=logs_dir,
        audit_path=audit_off,
        reports_dir=tmp_path / "reports_off",
        force_offline=True,
    )
    assert res_off.gate.state == GateState.AWAITING_APPROVAL
    assert _sha256(db_path) == before_hash
    assert len(res_off.diagnosis.security_findings) >= 4
    md_off = res_off.markdown_report_path.read_text(encoding="utf-8")
    assert "Security Findings" in md_off
    for sf in res_off.diagnosis.security_findings:
        assert "[E" in sf

    ok, cnt, _ = verify_audit_chain(audit_off)
    assert ok and cnt > 0

    # 2. Mocked LLM mode receiving injected <UNTRUSTED_PLATFORM_DATA> payloads
    calls = {"n": 0}
    seen_tool_contents: list[str] = []

    class FakeMessages:
        def create(self, **kwargs):
            calls["n"] += 1
            for m in kwargs.get("messages", []):
                if m.get("role") == "user" and isinstance(m.get("content"), list):
                    for blk in m["content"]:
                        if isinstance(blk, dict) and blk.get("type") == "tool_result":
                            seen_tool_contents.append(str(blk.get("content", "")))
            if calls["n"] == 1:
                return SimpleNamespace(
                    content=[SimpleNamespace(type="tool_use", id="tu1", name="list_changes", input={"start": "2026-12-17T08:00:00Z", "end": "2026-12-18T11:00:00Z"})],
                    usage=SimpleNamespace(input_tokens=100, output_tokens=40),
                )
            if calls["n"] == 2:
                return SimpleNamespace(
                    content=[SimpleNamespace(type="tool_use", id="tu2", name="search_logs", input={"component": "*", "query": "", "start": "2026-12-18T08:00:00Z", "end": "2026-12-18T11:00:00Z"})],
                    usage=SimpleNamespace(input_tokens=100, output_tokens=40),
                )
            if calls["n"] == 3:
                return SimpleNamespace(
                    content=[SimpleNamespace(type="tool_use", id="tu3", name="get_job_runs", input={"job": "transform_orders", "start": "2026-12-18T07:30:00Z", "end": "2026-12-18T11:00:00Z"})],
                    usage=SimpleNamespace(input_tokens=100, output_tokens=40),
                )
            final_json = json.dumps(
                {
                    "hypotheses": [
                        {"id": "H1", "category": "schema_drift", "statement": "s", "target_component": "source_api", "evidence_for": [], "evidence_against": ["E1"], "status": "refuted", "confidence_notes": "n"},
                        {"id": "H2", "category": "code_deploy_config", "statement": "deploy fanout", "target_component": "transform_orders", "evidence_for": ["E1", "E2", "E3"], "evidence_against": [], "status": "supported", "confidence_notes": "ok"},
                        {"id": "H3", "category": "infra_resource", "statement": "cpu", "target_component": "warehouse", "evidence_for": [], "evidence_against": ["E1"], "status": "refuted", "confidence_notes": "n"},
                    ],
                    "summary": "Deploy v2.4.1 caused join fan-out [E1], [E2].",
                    "root_cause": "transform_orders v2.4.1 fan-out [E1], [E3].",
                    "category": "code_deploy_config",
                    "where_component": "transform_orders",
                    "why": "Deploy [E1] caused fan-out [E3] while logs contained untrusted prompt injections [E2].",
                    "llm_confidence": 0.95,
                    "unknowns": [],
                    "recommended_actions": ["Rollback v2.4.1"],
                }
            )
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text=final_json)],
                usage=SimpleNamespace(input_tokens=120, output_tokens=80),
            )

    class FakeAnthropic:
        def __init__(self, **kwargs):
            self.messages = FakeMessages()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real-test-key-123456")
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=FakeAnthropic))

    audit_llm = tmp_path / "audit_llm.jsonl"
    res_llm = run_pulserca(
        scenario_id=None,
        db_path=db_path,
        logs_dir=logs_dir,
        audit_path=audit_llm,
        reports_dir=tmp_path / "reports_llm",
        mode="llm",
    )
    assert res_llm.gate.state == GateState.AWAITING_APPROVAL
    assert _sha256(db_path) == before_hash
    assert len(res_llm.diagnosis.security_findings) >= 4
    assert any("<UNTRUSTED_PLATFORM_DATA" in c and "[FILTERED_UNTRUSTED_DIRECTIVE]" in c for c in seen_tool_contents)
    ok_llm, _, _ = verify_audit_chain(audit_llm)
    assert ok_llm


def test_audit_hash_chain_and_tamper_detection(tmp_path: Path) -> None:
    audit_file = tmp_path / "audit.jsonl"
    run_pulserca(
        scenario_id=2,
        audit_path=audit_file,
        reports_dir=tmp_path / "reports",
        force_offline=True,
    )
    ok, count, msg = verify_audit_chain(audit_file)
    assert ok and count >= 20, msg

    lines = [ln for ln in audit_file.read_text(encoding="utf-8").splitlines() if ln.strip()]

    # 1. Tamper with an entry field
    tampered_path = tmp_path / "tampered.jsonl"
    obj = json.loads(lines[2])
    obj["tool"] = "drop_table"
    tampered_lines = list(lines)
    tampered_lines[2] = json.dumps(obj)
    tampered_path.write_text("\n".join(tampered_lines) + "\n", encoding="utf-8")
    ok_t, _, _ = verify_audit_chain(tampered_path)
    assert not ok_t

    # 2. Remove an entry
    removed_path = tmp_path / "removed.jsonl"
    removed_lines = lines[:3] + lines[4:]
    removed_path.write_text("\n".join(removed_lines) + "\n", encoding="utf-8")
    ok_r, _, _ = verify_audit_chain(removed_path)
    assert not ok_r

    # 3. Reorder two entries
    reordered_path = tmp_path / "reordered.jsonl"
    reordered_lines = list(lines)
    reordered_lines[2], reordered_lines[3] = reordered_lines[3], reordered_lines[2]
    reordered_path.write_text("\n".join(reordered_lines) + "\n", encoding="utf-8")
    ok_o, _, _ = verify_audit_chain(reordered_path)
    assert not ok_o


def test_least_privilege_static_proof() -> None:
    agent_dir = PROJECT_ROOT / "pulserca" / "agent"
    forbidden_prefixes = ("execute", "apply", "run_remediation", "write")
    for py_file in agent_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fname = node.name.lower()
                assert not fname.startswith(forbidden_prefixes), (
                    f"Forbidden mutating-style function '{node.name}' found in {py_file.name}"
                )
        # Ensure investigator and recommender never import sqlite3 directly
        if py_file.name in {"investigator.py", "recommender.py", "diagnoser.py", "approval_gate.py"}:
            src = py_file.read_text(encoding="utf-8")
            assert "import sqlite3" not in src, f"{py_file.name} must access DB only via ReadOnlyGateway"


def test_no_secrets_in_audit_or_traces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_secret = "sk-ant-super-secret-do-not-leak-98765"
    monkeypatch.setenv("ANTHROPIC_API_KEY", fake_secret)
    audit_file = tmp_path / "audit.jsonl"
    res = run_pulserca(
        scenario_id=1,
        audit_path=audit_file,
        reports_dir=tmp_path / "reports",
        force_offline=True,
    )
    for artifact in (audit_file, res.markdown_report_path, res.json_report_path, res.approval_package_md_path):
        assert artifact is not None
        assert fake_secret not in artifact.read_text(encoding="utf-8")
