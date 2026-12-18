"""Configuration and path helpers for PulseRCA."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
LOGS_DIR = DATA_DIR / "logs"
SCENARIOS_DIR = DATA_DIR / "scenarios"
REPORTS_DIR = PROJECT_ROOT / "reports"
AUDIT_DIR = PROJECT_ROOT / "audit"
AUDIT_LOG_PATH = AUDIT_DIR / "audit.jsonl"
DEFAULT_DB_PATH = DATA_DIR / "platform.db"


SCENARIO_NAMES: dict[int, str] = {
    1: "Upstream Schema Drift",
    2: "Bad Deploy Join Fan-Out",
    3: "Kafka Partition Skew",
    4: "Upstream Source Outage",
    5: "Warehouse Resource Contention",
    6: "Ambiguous Overlapping Signals",
}


@dataclass(frozen=True)
class ScenarioPaths:
    scenario_id: int | None
    db_path: Path
    logs_dir: Path
    ground_truth_path: Path | None


def get_scenario_paths(scenario_id: int | None = None) -> ScenarioPaths:
    """Resolve DB, logs, and optional ground truth paths for a scenario or default."""
    if scenario_id is None:
        gt = DATA_DIR / "ground_truth.json"
        return ScenarioPaths(
            scenario_id=None,
            db_path=DEFAULT_DB_PATH,
            logs_dir=LOGS_DIR,
            ground_truth_path=gt if gt.exists() else None,
        )

    scenario_dir = SCENARIOS_DIR / f"scenario_{scenario_id}"
    return ScenarioPaths(
        scenario_id=scenario_id,
        db_path=scenario_dir / "platform.db",
        logs_dir=scenario_dir / "logs",
        ground_truth_path=scenario_dir / "ground_truth.json",
    )


def get_anthropic_api_key() -> str | None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    return key or None


def get_anthropic_model() -> str:
    return os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-20250514").strip() or "claude-sonnet-4-20250514"


def get_max_steps() -> int:
    raw = os.environ.get("PULSERCA_MAX_STEPS", "14").strip()
    try:
        return max(4, min(30, int(raw)))
    except ValueError:
        return 14
