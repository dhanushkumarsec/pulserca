"""CLI entrypoint: python -m pulserca.run --scenario 2"""

from __future__ import annotations

import argparse
import sys

from pulserca.agent.orchestrator import run_pulserca


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PulseRCA on a scenario or default platform DB.")
    parser.add_argument(
        "--scenario",
        type=int,
        default=None,
        choices=range(1, 7),
        help="Scenario ID (1-6). If omitted, uses data/platform.db.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Force deterministic offline investigator even if ANTHROPIC_API_KEY is set.",
    )
    args = parser.parse_args()

    result = run_pulserca(scenario_id=args.scenario, force_offline=args.offline)
    d = result.diagnosis

    print(f"Incident:    {d.incident_id} (mode={d.mode}, tool_calls={d.total_tool_calls})")
    print(f"Category:    {d.category}")
    print(f"Where:       {d.where_component} | path={' -> '.join(d.lineage_path)}")
    print(f"Onset:       {d.estimated_onset_ts}")
    print(f"Confidence:  {d.confidence:.2f} ({d.confidence_label})")
    print(f"Summary:     {d.summary}")
    print(f"Root Cause:  {d.root_cause}")
    print(f"Reports:     {result.markdown_report_path} | {result.json_report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
