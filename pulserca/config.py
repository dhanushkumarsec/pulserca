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
APPROVALS_DIR = PROJECT_ROOT / "approvals"
HANDOFF_DIR = PROJECT_ROOT / "handoff"
TRACES_DIR = PROJECT_ROOT / "traces"
SAMPLES_DIR = PROJECT_ROOT / "samples"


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
    if not key or key.startswith("sk-ant-xxxx"):
        return None
    return key


def get_anthropic_model() -> str:
    return os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6").strip() or "claude-sonnet-4-6"


def get_investigator_mode() -> str:
    raw = os.environ.get("INVESTIGATOR_MODE", "auto").strip().lower()
    if raw in {"auto", "llm", "offline"}:
        return raw
    return "auto"


def get_max_steps() -> int:
    raw = os.environ.get("MAX_TOOL_CALLS") or os.environ.get("PULSERCA_MAX_STEPS") or "16"
    try:
        return max(4, min(30, int(str(raw).strip())))
    except ValueError:
        return 16


def get_llm_max_tokens() -> int:
    raw = os.environ.get("LLM_MAX_TOKENS", "16000").strip()
    try:
        return max(1000, int(raw))
    except ValueError:
        return 16000


def get_llm_budget_usd() -> float:
    raw = os.environ.get("LLM_BUDGET_USD", "0.25").strip()
    try:
        return max(0.01, float(raw))
    except ValueError:
        return 0.25


def get_llm_timeout_sec() -> float:
    raw = os.environ.get("LLM_TIMEOUT_SEC", "45").strip()
    try:
        return max(5.0, float(raw))
    except ValueError:
        return 45.0
