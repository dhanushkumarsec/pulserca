"""CLI entrypoint: python -m pulserca.run_all"""

from __future__ import annotations

import argparse
import sys

from pulserca.agent.orchestrator import run_pulserca


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PulseRCA across all 6 scenarios.")
    parser.add_argument("--offline", action="store_true", help="Force deterministic offline mode.")
    args = parser.parse_args()

    print(f"{'Scenario':<10} {'Category':<20} {'Component':<18} {'Confidence':<16} {'Calls':<6} {'Report'}")
    print("-" * 100)
    for sid in range(1, 7):
        res = run_pulserca(scenario_id=sid, force_offline=args.offline)
        d = res.diagnosis
        print(
            f"{sid:<10} {d.category:<20} {d.where_component:<18} "
            f"{d.confidence:.2f} ({d.confidence_label:<6}) {d.total_tool_calls:<6} {res.markdown_report_path.name}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
