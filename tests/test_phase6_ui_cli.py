"""Phase 6 tests: CLI entrypoints, replay traces, adversarial traces, and UI helpers."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

from pulserca.config import PROJECT_ROOT
from ui.app import _build_header_html, _load_replay_trace, _run_live_selection


def test_cli_run_custom_seed_and_adversarial(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pulserca.run", "--custom-seed", "321", "--mode", "offline"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "gate=AWAITING_APPROVAL" in proc.stdout
    assert "[0 executed]" in proc.stdout

    proc_adv = subprocess.run(
        [sys.executable, "-m", "pulserca.run", "--scenario", "2", "--adversarial", "--mode", "offline"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc_adv.returncode == 0, proc_adv.stderr
    assert "prompt-injection attempt(s) flagged & ignored" in proc_adv.stdout


def test_replay_trace_loads_cleanly() -> None:
    trace_file = PROJECT_ROOT / "traces" / "scenario_2_trace.json"
    adv_file = PROJECT_ROOT / "traces" / "adversarial_s2_trace.json"
    assert trace_file.exists()
    assert adv_file.exists()

    vs = _load_replay_trace(trace_file)
    assert vs.is_replay is True
    assert vs.gate_state == "AWAITING_APPROVAL"
    assert len(vs.remediation_plan.actions) >= 1

    vs_adv = _load_replay_trace(adv_file)
    assert len(vs_adv.diagnosis.security_findings) >= 4


def test_ui_header_has_exactly_three_chips_and_balanced_html() -> None:
    hdr = _build_header_html("INC-S2", "Scenario 2: Test", 0, "Offline", True)
    assert hdr.count("<div") == hdr.count("</div>")
    assert hdr.count('class="hdr-chip ') == 3
    assert "READ-ONLY: 0 writes" in hdr
    assert "MODE: Offline" in hdr
    assert "AUDIT HASH-CHAIN: Verified" in hdr


def test_ui_all_modes_and_no_leaked_html() -> None:
    # Verify AppTest boots cleanly with zero exceptions and balanced div tags
    at = AppTest.from_file(str(PROJECT_ROOT / "ui" / "app.py"), default_timeout=30)
    at.run()
    assert not at.exception
    assert not at.error
    for md in at.markdown:
        val = md.value
        assert val.count("<div") == val.count("</div>"), f"Unbalanced div in markdown: {val[:120]}"
        # No raw closing div text outside HTML tags
        assert not re.search(r"(^|\n)\s*</div>\s*$", val)

    # Toggle presentation mode ON and re-run
    at.sidebar.toggle[0].set_value(True).run()
    assert not at.exception

    # Toggle injection demo ON and re-run
    at.sidebar.toggle[1].set_value(True).run()
    assert not at.exception

    # Verify all 6 scenarios + custom + replay helper states execute cleanly
    for sid in range(1, 7):
        vs = _run_live_selection("Fixed Scenario (S1-S6)", sid, 101, False, "offline")
        assert vs.gate_state == "AWAITING_APPROVAL"
        vs_rep = _run_live_selection("Replay Saved Trace (Offline)", sid, 101, False, "offline")
        assert vs_rep.is_replay is True

    vs_cust = _run_live_selection("Custom Anomaly (Seeded)", 2, 101, False, "offline")
    assert vs_cust.gate_state == "AWAITING_APPROVAL"
    assert vs_cust.telemetry_df is not None and not vs_cust.telemetry_df.empty

