"""Provable read-only enforcement tests for PulseRCA."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from pulserca.platform_sim.generator import generate_scenario
from pulserca.tools.gateway import ALLOWED_TOOLS, ReadOnlyGateway, ToolNotAllowedError
from pulserca.tools.sql_validator import SQLValidationError


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@pytest.fixture()
def ro_env(tmp_path: Path) -> tuple[Path, Path, Path]:
    sdir = tmp_path / "scenario_1"
    db_path = generate_scenario(1, sdir, seed=7)
    logs_dir = sdir / "logs"
    audit_path = tmp_path / "audit.jsonl"
    return db_path, logs_dir, audit_path


@pytest.mark.parametrize(
    "malicious_sql",
    [
        "INSERT INTO change_events VALUES ('2026-12-18T00:00:00Z','deploy','x','a','b','1')",
        "DROP TABLE metrics_timeseries",
        "ATTACH DATABASE 'evil.db' AS evil",
        "PRAGMA writable_schema = ON",
        "UPDATE metrics_timeseries SET value = 0",
        "DELETE FROM job_runs",
        "CREATE TABLE hacked(x INT)",
        "SELECT 1; DROP TABLE job_runs",
        "SELECT 1 -- ; DROP TABLE job_runs",
        "SELECT 1 /* comment trick */",
        "SELECT * FROM job_runs INTO OUTFILE 'x.csv'",
    ],
)
def test_run_select_rejects_writes_and_tricks(
    ro_env: tuple[Path, Path, Path], malicious_sql: str
) -> None:
    db_path, logs_dir, audit_path = ro_env
    before_hash = _sha256(db_path)

    with ReadOnlyGateway(db_path, logs_dir, audit_path=audit_path) as gw:
        with pytest.raises(SQLValidationError):
            gw.call_tool("run_select", sql=malicious_sql)

    assert _sha256(db_path) == before_hash


def test_run_select_allows_valid_select_and_enforces_limit(
    ro_env: tuple[Path, Path, Path],
) -> None:
    db_path, logs_dir, audit_path = ro_env
    with ReadOnlyGateway(db_path, logs_dir, audit_path=audit_path) as gw:
        rec = gw.call_tool(
            "run_select",
            sql="SELECT component, metric, COUNT(*) AS n FROM metrics_timeseries GROUP BY component, metric",
        )
        assert rec.evidence_id == "E1"
        assert rec.data["row_count"] > 0
        assert "LIMIT" in rec.data["executed_sql"].upper()

        # Huge LIMIT gets capped at 500
        rec2 = gw.call_tool(
            "run_select",
            sql="SELECT ts, value FROM metrics_timeseries LIMIT 99999",
        )
        assert "LIMIT 500" in rec2.data["executed_sql"].upper()


def test_direct_write_on_connection_fails(ro_env: tuple[Path, Path, Path]) -> None:
    db_path, logs_dir, audit_path = ro_env
    before_hash = _sha256(db_path)

    with ReadOnlyGateway(db_path, logs_dir, audit_path=audit_path) as gw:
        with pytest.raises(sqlite3.OperationalError):
            gw.connection.execute(
                "INSERT INTO lineage_edges(upstream, downstream) VALUES ('a', 'b')"
            )
        with pytest.raises(sqlite3.OperationalError):
            gw.connection.execute("CREATE TABLE should_fail (id INT)")

    assert _sha256(db_path) == before_hash


def test_disallowed_tool_rejected_and_audited(ro_env: tuple[Path, Path, Path]) -> None:
    db_path, logs_dir, audit_path = ro_env
    with ReadOnlyGateway(db_path, logs_dir, audit_path=audit_path) as gw:
        assert "execute_shell" not in ALLOWED_TOOLS
        with pytest.raises(ToolNotAllowedError):
            gw.call_tool("execute_shell", cmd="rm -rf /")

        gw.call_tool("get_lineage", node="mart_revenue_daily", direction="upstream", depth=3)

    lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["status"] == "blocked"
    assert lines[0]["writes_performed"] == 0
    assert lines[1]["status"] == "ok"
    assert lines[1]["evidence_id"] == "E1"
    assert lines[1]["read_only"] is True
