"""Tests for the simulated platform generator and 6 incident scenarios."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pulserca.config import DEFAULT_DB_PATH, LOGS_DIR, SCENARIOS_DIR
from pulserca.platform_sim.generator import generate_all


def test_generated_platform_and_scenarios(tmp_path: Path) -> None:
    if not DEFAULT_DB_PATH.exists():
        generate_all()

    assert DEFAULT_DB_PATH.exists()
    assert LOGS_DIR.exists()
    assert any(LOGS_DIR.glob("*.jsonl"))

    for sid in range(1, 7):
        sdir = SCENARIOS_DIR / f"scenario_{sid}"
        db_file = sdir / "platform.db"
        gt_file = sdir / "ground_truth.json"
        logs_dir = sdir / "logs"

        assert db_file.exists(), f"Missing DB for scenario {sid}"
        assert gt_file.exists(), f"Missing ground_truth.json for scenario {sid}"
        assert (logs_dir / "orders_raw.jsonl").exists()

        gt = json.loads(gt_file.read_text(encoding="utf-8"))
        for key in ("root_cause", "component", "time", "category"):
            assert key in gt

        conn = sqlite3.connect(f"file:{db_file.as_posix()}?mode=ro", uri=True)
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert {
                "metrics_timeseries",
                "job_runs",
                "change_events",
                "schema_history",
                "lineage_edges",
            }.issubset(tables)
            cnt = conn.execute("SELECT COUNT(*) FROM metrics_timeseries").fetchone()[0]
            assert cnt >= 300_000
        finally:
            conn.close()
