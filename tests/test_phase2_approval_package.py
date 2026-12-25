"""Phase 2 tests: Approval package generation (.md/.json) and PowerShell scripts."""

from __future__ import annotations

import json
from pathlib import Path

from pulserca.agent.orchestrator import run_pulserca
from pulserca.config import PROJECT_ROOT


def test_approval_package_md_and_json_created(tmp_path: Path) -> None:
    res = run_pulserca(
        scenario_id=2,
        audit_path=tmp_path / "audit.jsonl",
        reports_dir=tmp_path / "reports",
        force_offline=True,
    )
    assert res.approval_package_md_path is not None and res.approval_package_md_path.exists()
    assert res.approval_package_json_path is not None and res.approval_package_json_path.exists()

    md = res.approval_package_md_path.read_text(encoding="utf-8")
    for required_heading in (
        "Executive Summary",
        "Diagnosis, Confidence Rubric & Evidence",
        "Hypotheses Ruled Out",
        "Ranked Remediation Actions",
        "Open Questions / Unknowns",
        "Audit Summary",
        "Human Approval Block",
        "Request more investigation",
    ):
        assert required_heading in md

    pkg = json.loads(res.approval_package_json_path.read_text(encoding="utf-8"))
    assert pkg["gate_state"] == "AWAITING_APPROVAL"
    assert pkg["audit_summary"]["writes_performed"] == 0
    assert pkg["audit_summary"]["checksum_unchanged"] is True


def test_powershell_scripts_exist() -> None:
    scripts_dir = PROJECT_ROOT / "scripts"
    for name in ("setup.ps1", "data.ps1", "test.ps1", "eval.ps1", "demo.ps1", "traces.ps1"):
        assert (scripts_dir / name).exists(), f"Missing {name}"
