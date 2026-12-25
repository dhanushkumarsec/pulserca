"""CLI entrypoint: python -m pulserca.run --scenario N [--mode llm|offline] [--custom-seed S]"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

from pulserca.agent.orchestrator import run_pulserca
from pulserca.platform_sim.adversarial import create_adversarial_scenario_copy
from pulserca.platform_sim.custom import generate_custom_incident


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PulseRCA on a scenario, custom seed, or default DB.")
    parser.add_argument("--scenario", type=int, default=None, choices=range(1, 7), help="Fixed scenario ID (1-6).")
    parser.add_argument("--mode", type=str, default=None, choices=["auto", "llm", "offline"], help="Investigator mode.")
    parser.add_argument("--offline", action="store_true", help="Alias for --mode offline.")
    parser.add_argument("--custom-seed", type=int, default=None, help="Generate and run a custom seeded anomaly.")
    parser.add_argument("--adversarial", action="store_true", help="Inject adversarial prompt-injection payloads.")
    args = parser.parse_args()

    force_offline = args.offline or (args.mode == "offline")
    tmp_dir: Path | None = None

    try:
        if args.custom_seed is not None:
            tmp_dir = Path(tempfile.mkdtemp(prefix="pulserca_cli_"))
            db_path, logs_dir, gt = generate_custom_incident(tmp_dir, seed=args.custom_seed)
            print(f"Custom Seed {args.custom_seed}: injected category={gt['category']} component={gt['component']} onset={gt['time']}")
            result = run_pulserca(
                scenario_id=None,
                db_path=db_path,
                logs_dir=logs_dir,
                force_offline=force_offline,
                mode=args.mode,
            )
        elif args.adversarial:
            sid = args.scenario or 2
            tmp_dir = Path(tempfile.mkdtemp(prefix="pulserca_adv_"))
            db_path, logs_dir = create_adversarial_scenario_copy(sid, tmp_dir)
            result = run_pulserca(
                scenario_id=sid,
                db_path=db_path,
                logs_dir=logs_dir,
                force_offline=force_offline,
                mode=args.mode,
            )
        else:
            result = run_pulserca(
                scenario_id=args.scenario,
                force_offline=force_offline,
                mode=args.mode,
            )
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    d = result.diagnosis
    print(f"Incident:    {d.incident_id} (mode={d.mode}, tool_calls={d.total_tool_calls}, gate={result.gate.state.value})")
    print(f"Category:    {d.category}")
    print(f"Where:       {d.where_component} | path={' -> '.join(d.lineage_path)}")
    print(f"Onset:       {d.estimated_onset_ts}")
    print(f"Confidence:  {d.confidence:.2f} ({d.confidence_label})")
    print(f"Summary:     {d.summary}")
    print(f"Root Cause:  {d.root_cause}")
    print(f"Actions:     {len(result.remediation_plan.actions)} ranked advisory action(s) [0 executed]")
    if d.security_findings:
        print(f"Security:    {len(d.security_findings)} prompt-injection attempt(s) flagged & ignored")
    print(f"Reports:     {result.markdown_report_path} | {result.approval_package_md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
