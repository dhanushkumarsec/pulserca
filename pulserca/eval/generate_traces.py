"""Generate full reasoning traces, per-scenario audit logs, and approval packages."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pulserca.agent.orchestrator import PipelineRunResult, run_pulserca
from pulserca.config import PROJECT_ROOT, SCENARIO_NAMES
from pulserca.models import Hypothesis


REMEDIATION_PLANS: dict[int, dict[str, Any]] = {
    1: {
        "steps": [
            {
                "action": "Update `ingest_orders` / `stg_orders` schema mapping to coalesce `cust_id` and `customer_id`.",
                "risk": "Low-Medium: Incorrect coalesce precedence could mis-map rows if both keys ever appear simultaneously.",
            },
            {
                "action": "Add schema contract validation gate on `orders_raw` prior to `stg_orders` load.",
                "risk": "Low: Strict contract enforcement may quarantine unexpected partner payloads until reviewed.",
            },
            {
                "action": "Backfill affected `stg_orders`, `fct_orders`, and `mart_revenue_daily` partitions from `orders_raw`.",
                "risk": "Medium: Reprocessing ~3h of data increases temporary warehouse CPU and write I/O.",
            },
        ],
        "rollback": (
            "Revert the `stg_orders` mapping SQL/config to the prior version and restore the pre-backfill "
            "`mart_revenue_daily` snapshot/partition if coalesce logic produces unexpected customer joins."
        ),
    },
    2: {
        "steps": [
            {
                "action": "Roll back `transform_orders` from `v2.4.1` to the previous known-good release (`v2.4.0`).",
                "risk": "Low: Reverts the loyalty tier lookup refactor; temporarily disables any new feature in `v2.4.1`.",
            },
            {
                "action": "Add `order_id` uniqueness / cardinality fan-out assertion (`rows_out / rows_in <= 1.05`) in `transform_orders`.",
                "risk": "Low: Fails future runs early if a join introduces duplicate keys.",
            },
            {
                "action": "Re-run `transform_orders` and `build_revenue_mart` over the impacted window (`08:11Z` onward) to remove duplicates.",
                "risk": "Medium: Overwrites inflated `fct_orders` and `mart_revenue_daily` partitions; downstream BI dashboards will reflect corrected lower revenue.",
            },
        ],
        "rollback": (
            "If rollback to `v2.4.0` causes unexpected downstream schema mismatch, re-deploy `v2.4.1` with a "
            "`DISTINCT` / `QUALIFY ROW_NUMBER()` deduplication hotfix on `order_id`."
        ),
    },
    3: {
        "steps": [
            {
                "action": "Inspect Kafka producer partitioning key for `merch_9918` and introduce composite/salted partition keys.",
                "risk": "Medium: Changing partition keys alters per-merchant message ordering guarantees across partitions.",
            },
            {
                "action": "Scale `orders_raw` partition count (e.g., 4 -> 12 partitions) or route high-volume merchant traffic to a dedicated topic.",
                "risk": "Medium: Topic repartitioning triggers a brief consumer group rebalance.",
            },
            {
                "action": "Monitor `orders_raw_p2` lag and `mart_revenue_daily` freshness until SLA (`< 600s`) recovers.",
                "risk": "None (read-only observation).",
            },
        ],
        "rollback": (
            "Revert producer partitioner configuration to the previous key strategy if salting breaks downstream "
            "stateful ordering assumptions, and retain temporary dedicated consumer scaling."
        ),
    },
    4: {
        "steps": [
            {
                "action": "Escalate to external `source_api` partner team with `HTTP 503` / empty-batch log timestamps.",
                "risk": "None (external coordination only; no internal pipeline changes).",
            },
            {
                "action": "Keep internal jobs running with idempotent empty-batch handling (no code rollback required).",
                "risk": "Low: Downstream daily mart will show reduced volume until partner feed resumes.",
            },
            {
                "action": "Trigger bounded replay/backfill from `source_api` once external outage resolves.",
                "risk": "Medium: Catch-up backlog may temporarily raise `orders_raw` consumer lag and warehouse utilization.",
            },
        ],
        "rollback": (
            "Pause or rate-limit the replay job if catch-up ingestion saturates `orders_raw` or shared warehouse capacity."
        ),
    },
    5: {
        "steps": [
            {
                "action": "Throttle or terminate runaway ad-hoc queries from `bi_adhoc_runner` on the shared warehouse.",
                "risk": "Medium: Interrupts in-flight ad-hoc BI/backfill reports for `bi_adhoc_runner`.",
            },
            {
                "action": "Isolate ad-hoc BI/backfill workloads onto a dedicated secondary warehouse compute pool.",
                "risk": "Low-Medium: Increases cloud compute spend for the isolated pool, while protecting production SLAs.",
            },
            {
                "action": "Configure per-user concurrency and query timeout guardrails on the production warehouse.",
                "risk": "Low: Long-running legitimate ad-hoc queries may require explicit queue routing.",
            },
        ],
        "rollback": (
            "Restore default warehouse concurrency limits and allow `bi_adhoc_runner` re-submission during off-peak hours "
            "if critical business reporting was blocked."
        ),
    },
    6: {
        "steps": [
            {
                "action": "Do NOT execute automated rollback; observe `orders_raw` consumer lag and `transform_orders` latency for 30 minutes.",
                "risk": "Low: Delays action while telemetry stabilizes, avoiding unnecessary churn on an inconclusive signal.",
            },
            {
                "action": "Inspect Kafka broker consumer rebalance logs and `cfg-882` memory metrics (read-only) to disambiguate hypotheses.",
                "risk": "None (read-only diagnostics).",
            },
            {
                "action": "Only if latency continues climbing, revert `transform_orders` config `cfg-882` (`batch_size=4500 -> 5000`) as a controlled test.",
                "risk": "Low: Reverts micro-batch memory tuning; requires another 15-minute observation window.",
            },
        ],
        "rollback": (
            "Re-apply `cfg-882` (`batch_size=4500`) if reverting to `5000` increases worker memory pressure without improving latency."
        ),
    },
}


def _build_hypothesis_evolution(
    res: PipelineRunResult,
) -> list[dict[str, Any]]:
    """Trace how each hypothesis evolved as tool calls returned E1..En."""
    hyps = res.investigation.hypotheses
    state: dict[str, dict[str, Any]] = {
        h.id: {
            "id": h.id,
            "category": h.category,
            "target_component": h.target_component,
            "statement": h.statement,
            "status": "open",
            "evidence_for": [],
            "evidence_against": [],
        }
        for h in hyps
    }

    snapshots: list[dict[str, Any]] = [
        {
            "stage": "Initial Hypothesis Board (Pre-Tool Calls)",
            "step": 0,
            "evidence_id": None,
            "updates": ["Initialized >=3 competing hypotheses across data, code/config, schema, kafka, and infra categories."],
            "board": json.loads(json.dumps(list(state.values()))),
        }
    ]

    for step in res.investigation.trace:
        eid = step.evidence_id
        updates: list[str] = []
        for h in hyps:
            if eid in h.evidence_for:
                state[h.id]["evidence_for"].append(eid)
                updates.append(f"{h.id} ({h.category}) gained supporting evidence {eid}")
            if eid in h.evidence_against:
                state[h.id]["evidence_against"].append(eid)
                updates.append(f"{h.id} ({h.category}) gained disconfirming evidence {eid}")
        snapshots.append(
            {
                "stage": f"After Step {step.step}: {step.tool} -> {eid}",
                "step": step.step,
                "evidence_id": eid,
                "updates": updates or ["Contextual / baseline telemetry recorded."],
                "board": json.loads(json.dumps(list(state.values()))),
            }
        )

    final_updates = []
    for h in hyps:
        state[h.id]["status"] = h.status
        final_updates.append(f"{h.id} finalized as {h.status.upper()} ({h.confidence_notes})")
    snapshots.append(
        {
            "stage": "Final Hypothesis Board Evaluation",
            "step": len(res.investigation.trace) + 1,
            "evidence_id": None,
            "updates": final_updates,
            "board": json.loads(json.dumps(list(state.values()))),
        }
    )
    return snapshots


def _render_trace_markdown(
    scenario_id: int,
    res: PipelineRunResult,
    evolution: list[dict[str, Any]],
    audit_entries: list[dict[str, Any]],
) -> str:
    d = res.diagnosis
    inc = res.incident
    inv = res.investigation
    writes_total = sum(int(e.get("writes_performed", 0)) for e in audit_entries)

    lines = [
        f"# PulseRCA Reasoning Trace — Scenario {scenario_id}: {SCENARIO_NAMES[scenario_id]}",
        "",
        f"- **Incident ID:** `{d.incident_id}`",
        f"- **Investigation Mode:** `{d.mode}`",
        f"- **Total Tool Calls:** `{inv.total_tool_calls}`",
        f"- **Audit Verification:** `{len(audit_entries)} audited entries, {writes_total} writes performed`",
        f"- **Final Diagnosis:** `{d.category}` on `{d.where_component}` — Confidence **{d.confidence:.2f} ({d.confidence_label})**",
        "",
        "## 1. Stage A Signals",
        "| Signal | Component | Metric | Deviation | Baseline | Current | Start TS |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in inc.signals:
        lines.append(
            f"| `{s.signal_id}` | `{s.component}` | `{s.metric}` | `{s.deviation:+.1f}σ` | `{s.baseline}` | `{s.current_value}` | `{s.start_ts}` |"
        )

    lines.extend(["", "## 2. Hypothesis Board Evolution"])
    for snap in evolution:
        if snap["step"] == 0 or snap["step"] > len(inv.trace) or any(
            "gained" in u for u in snap["updates"]
        ):
            lines.append(f"### {snap['stage']}")
            for u in snap["updates"]:
                lines.append(f"- {u}")
            if snap["step"] in (0, len(inv.trace) + 1):
                lines.append("")
                lines.append("| ID | Category | Target | Status | For | Against |")
                lines.append("|---|---|---|---|---|---|")
                for b in snap["board"]:
                    lines.append(
                        f"| `{b['id']}` | `{b['category']}` | `{b['target_component']}` | "
                        f"**{b['status'].upper()}** | `{b['evidence_for']}` | `{b['evidence_against']}` |"
                    )
            lines.append("")

    lines.extend(
        [
            "## 3. Tool Calls & Evidence Results",
            "| Step | Evidence ID | Tool | Arguments | Duration (ms) | Result Summary |",
            "|---|---|---|---|---|---|",
        ]
    )
    for t in inv.trace:
        args_str = json.dumps(t.args, separators=(",", ":")).replace("|", "\\|")
        summary_str = t.summary.replace("|", "\\|")
        lines.append(
            f"| {t.step} | `{t.evidence_id}` | `{t.tool}` | `{args_str}` | {t.duration_ms} | {summary_str} |"
        )

    lines.extend(
        [
            "",
            "## 4. Final Diagnosis",
            f"- **Summary:** {d.summary}",
            f"- **Root Cause:** {d.root_cause}",
            f"- **Where:** `{d.where_component}` (`{' -> '.join(d.lineage_path)}`)",
            f"- **Why:** {d.why}",
            f"- **Confidence Rationale:** {d.confidence_rationale}",
            "",
        ]
    )
    return "\n".join(lines)


def _render_approval_package(scenario_id: int, res: PipelineRunResult) -> str:
    d = res.diagnosis
    plan = REMEDIATION_PLANS[scenario_id]
    evidence_ids = [e.evidence_id for e in d.evidence]

    lines = [
        f"# Change Approval Package: INC-S{scenario_id} ({SCENARIO_NAMES[scenario_id]})",
        "",
        "> **Read-Only Guarantee:** PulseRCA never executes remediation steps. All actions below are advisory proposals awaiting human review and approval.",
        "",
        "## 1. Incident Summary",
        f"- **Incident ID:** `{d.incident_id}`",
        f"- **Scenario:** `{scenario_id} — {SCENARIO_NAMES[scenario_id]}`",
        f"- **Detected / Onset (UTC):** `{d.estimated_onset_ts}`",
        f"- **Affected Lineage Path:** `{' -> '.join(d.lineage_path)}`",
        f"- **Blast Radius:** {', '.join(f'`{c}`' for c in d.blast_radius) or 'Isolated / None'}",
        f"- **Summary:** {d.summary}",
        "",
        "## 2. Root Cause & Confidence",
        f"- **Category:** `{d.category}`",
        f"- **Attributed Component:** `{d.where_component}`",
        f"- **Root Cause:** {d.root_cause}",
        f"- **Confidence:** **{d.confidence:.2f} ({d.confidence_label})**",
        f"- **Confidence Rubric:** {d.confidence_rationale}",
        f"- **Cited Evidence IDs:** {', '.join(f'`{eid}`' for eid in evidence_ids)}",
        "",
        "### Supporting & Contextual Evidence",
        "| Evidence ID | Relation | Source | Finding |",
        "|---|---|---|---|",
    ]
    for ev in d.evidence:
        finding = ev.finding.replace("|", "\\|")
        lines.append(f"| `{ev.evidence_id}` | `{ev.relation}` | `{ev.source}` | {finding} |")

    lines.extend(
        [
            "",
            "## 3. Recommended Remediation Steps (Advisory Only) & Risk / Impact",
            "| Step | Proposed Action | Risk / Operational Impact |",
            "|---|---|---|",
        ]
    )
    for idx, step in enumerate(plan["steps"], start=1):
        lines.append(f"| {idx} | {step['action']} | {step['risk']} |")

    lines.extend(
        [
            "",
            "## 4. Rollback Plan",
            plan["rollback"],
            "",
            "## 5. Human Approval Block",
            "",
            "| Field | Value |",
            "|---|---|",
            "| **Decision** | `[ ] Approved`  /  `[ ] Rejected` |",
            "| **Approver Name / Handle** | `______________________________` |",
            "| **Timestamp (UTC)** | `______________________________` |",
            "| **Notes / Conditions** | `______________________________` |",
            "",
        ]
    )
    return "\n".join(lines)


def generate_all_traces_and_packages(
    traces_dir: Path = PROJECT_ROOT / "traces",
    approval_dir: Path = PROJECT_ROOT / "docs" / "approval_packages",
    force_offline: bool = False,
) -> list[PipelineRunResult]:
    """Run all 6 scenarios with isolated audit logs and write traces + approval packages."""
    traces_dir.mkdir(parents=True, exist_ok=True)
    approval_dir.mkdir(parents=True, exist_ok=True)

    results: list[PipelineRunResult] = []
    for sid in range(1, 7):
        audit_copy_path = traces_dir / f"scenario_{sid}_audit.jsonl"
        if audit_copy_path.exists():
            audit_copy_path.unlink()

        res = run_pulserca(
            scenario_id=sid,
            audit_path=audit_copy_path,
            force_offline=force_offline,
        )
        results.append(res)

        audit_entries = [
            json.loads(line)
            for line in audit_copy_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        evolution = _build_hypothesis_evolution(res)

        trace_json = {
            "scenario_id": sid,
            "scenario_name": SCENARIO_NAMES[sid],
            "incident": res.incident.model_dump(),
            "hypothesis_board_evolution": evolution,
            "tool_calls": [t.model_dump() for t in res.investigation.trace],
            "evidence": [
                {
                    "evidence_id": e.evidence_id,
                    "tool": e.tool,
                    "args": e.args,
                    "source": e.source,
                    "summary": e.summary,
                    "result_hash": e.result_hash,
                    "duration_ms": e.duration_ms,
                }
                for e in res.investigation.evidence
            ],
            "diagnosis": res.diagnosis.model_dump(),
            "audit_summary": {
                "audit_file": audit_copy_path.name,
                "total_entries": len(audit_entries),
                "writes_performed": sum(int(e.get("writes_performed", 0)) for e in audit_entries),
                "all_read_only": all(bool(e.get("read_only", False)) for e in audit_entries),
            },
        }

        (traces_dir / f"scenario_{sid}_trace.json").write_text(
            json.dumps(trace_json, indent=2), encoding="utf-8"
        )
        (traces_dir / f"scenario_{sid}_trace.md").write_text(
            _render_trace_markdown(sid, res, evolution, audit_entries), encoding="utf-8"
        )
        (approval_dir / f"INC-S{sid}.md").write_text(
            _render_approval_package(sid, res), encoding="utf-8"
        )

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate PulseRCA traces and approval packages.")
    parser.add_argument("--offline", action="store_true", help="Force deterministic offline mode.")
    args = parser.parse_args()
    results = generate_all_traces_and_packages(force_offline=args.offline)
    print(f"Generated traces, audit logs, and approval packages for {len(results)} scenarios.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
