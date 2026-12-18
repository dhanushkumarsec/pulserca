"""CLI script to generate the simulated data platform and 6 incident scenarios."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pulserca.platform_sim.generator import generate_all


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate PulseRCA simulated platform DB & logs.")
    parser.add_argument("--default-scenario", type=int, default=1, choices=range(1, 7))
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    generate_all(default_scenario=args.default_scenario, seed=args.seed)
    print(f"Generated all 6 scenarios + default data/platform.db (scenario {args.default_scenario}).")


if __name__ == "__main__":
    main()
