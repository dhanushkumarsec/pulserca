"""Stage B: Read-only investigative agent (Claude tool-use loop + offline deterministic fallback)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from pulserca.config import get_anthropic_api_key, get_anthropic_model, get_max_steps
from pulserca.models import (
    EvidenceRecord,
    Hypothesis,
    Incident,
    InvestigationResult,
    ToolTraceStep,
)
from pulserca.tools.gateway import ReadOnlyGateway


def _parse_iso(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fmt_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


ANTHROPIC_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "query_metrics",
        "description": "Query aggregated metrics_timeseries for a component and metric in [start, end].",
        "input_schema": {
            "type": "object",
            "properties": {
                "component": {"type": "string"},
                "metric": {"type": "string"},
                "start": {"type": "string", "description": "ISO8601 UTC timestamp"},
                "end": {"type": "string", "description": "ISO8601 UTC timestamp"},
                "agg": {"type": "string", "enum": ["avg", "min", "max", "sum", "count", "latest", "series"]},
            },
            "required": ["component", "metric", "start", "end", "agg"],
        },
    },
    {
        "name": "compare_to_baseline",
        "description": "Compare a component's metric over a recent window (e.g. '180m') against its seasonality-matched 7d baseline.",
        "input_schema": {
            "type": "object",
            "properties": {
                "component": {"type": "string"},
                "metric": {"type": "string"},
                "window": {"type": "string", "description": "Window like '180m' or '4h'"},
            },
            "required": ["component", "metric", "window"],
        },
    },
    {
        "name": "search_logs",
        "description": "Search read-only JSONL logs for a component (or '*' for all) within [start, end].",
        "input_schema": {
            "type": "object",
            "properties": {
                "component": {"type": "string"},
                "query": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
                "level": {"type": ["string", "null"]},
                "limit": {"type": "integer"},
            },
            "required": ["component", "query", "start", "end"],
        },
    },
    {
        "name": "get_lineage",
        "description": "Walk upstream/downstream data lineage graph from a node.",
        "input_schema": {
            "type": "object",
            "properties": {
                "node": {"type": "string"},
                "direction": {"type": "string", "enum": ["upstream", "downstream", "both"]},
                "depth": {"type": "integer"},
            },
            "required": ["node", "direction", "depth"],
        },
    },
    {
        "name": "list_changes",
        "description": "List deploy, config, schema_change, and infra events in [start, end].",
        "input_schema": {
            "type": "object",
            "properties": {
                "start": {"type": "string"},
                "end": {"type": "string"},
                "component": {"type": ["string", "null"]},
            },
            "required": ["start", "end"],
        },
    },
    {
        "name": "get_schema_history",
        "description": "Fetch schema_history changes for a table (or '*' for all) in [start, end].",
        "input_schema": {
            "type": "object",
            "properties": {
                "table": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
            },
            "required": ["table", "start", "end"],
        },
    },
    {
        "name": "get_job_runs",
        "description": "Fetch job_runs (status, duration, rows_in, rows_out) for a job (or '*') in [start, end].",
        "input_schema": {
            "type": "object",
            "properties": {
                "job": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
            },
            "required": ["job", "start", "end"],
        },
    },
    {
        "name": "run_select",
        "description": "Run a validated single SELECT SQL query (no comments/writes; LIMIT enforced).",
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
            },
            "required": ["sql"],
        },
    },
]


CLAUDE_SYSTEM_PROMPT = """You are PulseRCA, a strict read-only Site Reliability & Data Platform Investigator.
You are investigating an Incident detected by Stage A statistical anomaly detection.

RULES:
1. You ONLY have the 8 read-only tools provided. Every tool result returns an evidence_id like [E1], [E2], etc.
2. You MUST form >= 3 initial hypotheses spanning categories:
   - upstream_data (external outage/volume drop)
   - schema_drift (column rename/type drift)
   - code_deploy_config (bad deploy/join fan-out/config)
   - kafka_skew (hot partition / consumer lag)
   - infra_resource (warehouse CPU/queue contention)
3. Walk the lineage graph upstream from the affected component (`get_lineage`).
4. Correlate onset time with `change_events` (`list_changes`) and `schema_history` (`get_schema_history`).
5. Actively seek DISCONFIRMING evidence and compare against sibling components (`sync_inventory`, `orders_raw_p0..p3`, `warehouse`) to localize scope.
6. NEVER invent facts or evidence IDs. Every claim in your final JSON must cite at least one [E#] ID returned by a tool.
7. If evidence is weak, overlapping, or inconclusive (no single strong mechanism), keep competing hypotheses 'open' and report low confidence.

When finished investigating, return ONLY a valid JSON object (no markdown fences) with this exact schema:
{
  "hypotheses": [
    {
      "id": "H1",
      "category": "schema_drift|code_deploy_config|kafka_skew|upstream_data|infra_resource",
      "statement": "...",
      "target_component": "...",
      "evidence_for": ["E1"],
      "evidence_against": ["E2"],
      "status": "supported|refuted|open",
      "confidence_notes": "..."
    }
  ],
  "summary": "... (cite [E#])",
  "root_cause": "... (cite [E#])",
  "category": "schema_drift|code_deploy_config|kafka_skew|upstream_data|infra_resource|ambiguous",
  "where_component": "component_name",
  "why": "... causal chain with timestamps and [E#] citations ...",
  "llm_confidence": 0.0,
  "unknowns": ["..."],
  "recommended_actions": ["... (suggestions only)"]
}
"""


def _extract_json_block(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace_start = cleaned.find("{")
        brace_end = cleaned.rfind("}")
        if brace_start != -1 and brace_end > brace_start:
            cleaned = cleaned[brace_start : brace_end + 1]
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def investigate_with_claude(
    incident: Incident,
    gateway: ReadOnlyGateway,
    api_key: str,
    model: str,
    max_steps: int,
) -> InvestigationResult:
    """Run Claude tool-use loop through the ReadOnlyGateway."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    trace: list[ToolTraceStep] = []

    signals_summary = "\n".join(
        f"- {s.signal_id}: {s.component}.{s.metric} start={s.start_ts}, dev={s.deviation:+.1f}σ, "
        f"base={s.baseline}, cur={s.current_value}, sev={s.severity}"
        for s in incident.signals[:12]
    )
    user_msg = (
        f"Incident ID: {incident.incident_id}\n"
        f"Title: {incident.title}\n"
        f"Detected at: {incident.detected_at}, Earliest onset: {incident.start_ts}\n"
        f"Primary component: {incident.primary_component}, Primary metric: {incident.primary_metric}\n"
        f"Affected components: {incident.affected_components}\n"
        f"Signals:\n{signals_summary}\n\n"
        f"Budget: max {max_steps} tool calls. Begin by checking lineage, changes, schema history, job runs, "
        f"baseline comparisons (including sibling components & partitions), and logs."
    )

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_msg}]
    final_json: dict[str, Any] | None = None

    for step_idx in range(1, max_steps + 2):
        resp = client.messages.create(
            model=model,
            max_tokens=2048,
            system=CLAUDE_SYSTEM_PROMPT,
            tools=ANTHROPIC_TOOLS_SCHEMA,
            messages=messages,
        )

        assistant_blocks = resp.content
        messages.append({"role": "assistant", "content": assistant_blocks})

        tool_uses = [b for b in assistant_blocks if getattr(b, "type", None) == "tool_use"]
        if not tool_uses:
            text_parts = [getattr(b, "text", "") for b in assistant_blocks if getattr(b, "type", None) == "text"]
            parsed = _extract_json_block("\n".join(text_parts))
            if parsed is not None:
                final_json = parsed
                break
            # Ask once for properly formatted JSON
            messages.append(
                {
                    "role": "user",
                    "content": "Please output ONLY the valid JSON object matching the required schema, citing [E#] evidence IDs.",
                }
            )
            continue

        tool_results = []
        for tu in tool_uses:
            name = tu.name
            inp = dict(tu.input or {})
            try:
                rec = gateway.call_tool(name, **inp)
                trace.append(
                    ToolTraceStep(
                        step=len(trace) + 1,
                        tool=name,
                        args=inp,
                        evidence_id=rec.evidence_id,
                        duration_ms=rec.duration_ms,
                        summary=rec.summary,
                    )
                )
                payload = {
                    "evidence_id": rec.evidence_id,
                    "source": rec.source,
                    "summary": rec.summary,
                    "data": rec.data,
                }
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tu.id,
                        "content": json.dumps(payload, default=str)[:8000],
                    }
                )
            except Exception as exc:
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tu.id,
                        "is_error": True,
                        "content": f"Tool error: {exc}",
                    }
                )

        if step_idx >= max_steps:
            tool_results.append(
                {
                    "type": "text",
                    "text": "Tool budget reached. Produce your final JSON diagnosis now using only collected [E#] evidence.",
                }
            )
        messages.append({"role": "user", "content": tool_results})

    evidence = gateway.evidence_records
    if final_json is None:
        # Fallback synthesize from collected evidence if Claude exhausted steps without JSON
        return _synthesize_from_evidence(incident, evidence, trace, mode="claude")

    valid_ids = {e.evidence_id for e in evidence}
    hypotheses: list[Hypothesis] = []
    for i, h in enumerate(final_json.get("hypotheses", []), start=1):
        cat = str(h.get("category", "upstream_data"))
        if cat not in {"upstream_data", "code_deploy_config", "infra_resource", "schema_drift", "kafka_skew"}:
            cat = "upstream_data"
        st = str(h.get("status", "open"))
        if st not in {"open", "supported", "refuted"}:
            st = "open"
        hypotheses.append(
            Hypothesis(
                id=str(h.get("id", f"H{i}")),
                category=cat,  # type: ignore[arg-type]
                statement=str(h.get("statement", "")),
                target_component=str(h.get("target_component", incident.primary_component)),
                evidence_for=[eid for eid in h.get("evidence_for", []) if eid in valid_ids],
                evidence_against=[eid for eid in h.get("evidence_against", []) if eid in valid_ids],
                status=st,  # type: ignore[arg-type]
                confidence_notes=str(h.get("confidence_notes", "")),
            )
        )

    if len(hypotheses) < 3:
        hypotheses = _synthesize_from_evidence(incident, evidence, trace, mode="claude").hypotheses

    return InvestigationResult(
        incident=incident,
        mode="claude",
        hypotheses=hypotheses,
        evidence=evidence,
        trace=trace,
        total_tool_calls=len(trace),
        llm_summary=final_json.get("summary"),
        llm_root_cause=final_json.get("root_cause"),
        llm_category=final_json.get("category"),
        llm_where_component=final_json.get("where_component"),
        llm_why=final_json.get("why"),
        llm_confidence=final_json.get("llm_confidence"),
        llm_unknowns=list(final_json.get("unknowns", [])),
        llm_recommended_actions=list(final_json.get("recommended_actions", [])),
    )


def investigate_deterministic(
    incident: Incident,
    gateway: ReadOnlyGateway,
) -> InvestigationResult:
    """Deterministic rule-based investigator using strictly ReadOnlyGateway tools."""
    onset_dt = _parse_iso(incident.start_ts)
    end_dt = _parse_iso(incident.detected_at)
    change_start = _fmt_iso(onset_dt - timedelta(hours=24))
    recent_start = _fmt_iso(onset_dt - timedelta(minutes=45))
    end_iso = _fmt_iso(end_dt)

    trace: list[ToolTraceStep] = []

    def _call(tool: str, **kwargs: Any) -> EvidenceRecord:
        rec = gateway.call_tool(tool, **kwargs)
        trace.append(
            ToolTraceStep(
                step=len(trace) + 1,
                tool=tool,
                args=kwargs,
                evidence_id=rec.evidence_id,
                duration_ms=rec.duration_ms,
                summary=rec.summary,
            )
        )
        return rec

    # Step 1: Walk lineage upstream & downstream from primary affected component
    _call("get_lineage", node=incident.primary_component, direction="both", depth=7)

    # Step 2: Check change events within 24h lookback
    _call("list_changes", start=change_start, end=end_iso)

    # Step 3: Check schema history across tables
    _call("get_schema_history", table="*", start=change_start, end=end_iso)

    # Step 4: Check job runs across all jobs (including siblings) in incident window
    _call("get_job_runs", job="*", start=recent_start, end=end_iso)

    # Step 5: Check warehouse shared infra metrics
    _call("compare_to_baseline", component="warehouse", metric="warehouse_cpu_pct", window="180m")
    _call("compare_to_baseline", component="warehouse", metric="query_queue_depth", window="180m")

    # Step 6: Sibling localization check (sync_inventory)
    _call("compare_to_baseline", component="sync_inventory", metric="job_duration_sec", window="180m")

    # Step 7: Partition-level Kafka skew SQL check via validated SELECT
    _call(
        "run_select",
        sql=(
            "SELECT component, ROUND(AVG(value), 2) AS avg_lag, ROUND(MAX(value), 2) AS max_lag "
            "FROM metrics_timeseries "
            f"WHERE metric = 'kafka_partition_lag' AND component LIKE 'orders_raw_p%' AND ts >= '{incident.start_ts}' "
            "GROUP BY component ORDER BY avg_lag DESC"
        ),
    )

    # Step 8: Baseline comparisons for key pipeline indicators
    _call("compare_to_baseline", component="source_api", metric="row_count", window="180m")
    _call("compare_to_baseline", component="stg_orders", metric="null_rate_customer_id", window="180m")
    _call("compare_to_baseline", component="fct_orders", metric="duplicate_rate", window="180m")
    _call("compare_to_baseline", component="mart_revenue_daily", metric="revenue_usd", window="180m")
    _call("compare_to_baseline", component="orders_raw", metric="freshness_lag_sec", window="180m")

    # Step 9: Targeted log searches around incident onset
    log_start = _fmt_iso(onset_dt - timedelta(minutes=15))
    for comp in ["source_api", "orders_raw", "stg_orders", "transform_orders", "fct_orders", "warehouse", "ingest_orders"]:
        _call("search_logs", component=comp, query="", start=log_start, end=end_iso, limit=15)

    return _synthesize_from_evidence(incident, gateway.evidence_records, trace, mode="deterministic")


def _synthesize_from_evidence(
    incident: Incident,
    evidence: list[EvidenceRecord],
    trace: list[ToolTraceStep],
    mode: str,
) -> InvestigationResult:
    """Evaluate collected EvidenceRecords against 5 competing hypotheses."""
    by_source = {e.source: e for e in evidence}
    onset_dt = _parse_iso(incident.start_ts)

    def _get(src_prefix: str) -> EvidenceRecord | None:
        for e in evidence:
            if e.source == src_prefix or e.source.startswith(src_prefix):
                return e
        return None

    changes_rec = _get("change_events:all")
    schema_rec = _get("schema_history:*")
    jobs_rec = _get("job_runs:*")
    wh_cpu_rec = _get("baseline_comparison:warehouse.warehouse_cpu_pct")
    wh_q_rec = _get("baseline_comparison:warehouse.query_queue_depth")
    sib_rec = _get("baseline_comparison:sync_inventory.job_duration_sec")
    part_rec = _get("sqlite:run_select")
    src_rows_rec = _get("baseline_comparison:source_api.row_count")
    null_cust_rec = _get("baseline_comparison:stg_orders.null_rate_customer_id")
    dup_rec = _get("baseline_comparison:fct_orders.duplicate_rate")
    rev_rec = _get("baseline_comparison:mart_revenue_daily.revenue_usd")
    fresh_rec = _get("baseline_comparison:orders_raw.freshness_lag_sec")

    log_recs = {
        comp: _get(f"logs:{comp}")
        for comp in ["source_api", "orders_raw", "stg_orders", "transform_orders", "fct_orders", "warehouse", "ingest_orders"]
    }

    def _near_onset_events(etype: str | None = None, comp: str | None = None) -> list[dict[str, Any]]:
        if not changes_rec:
            return []
        out = []
        for ev in changes_rec.data.get("events", []):
            ev_dt = _parse_iso(ev["ts"])
            # Within [onset - 3h, onset + 30m]
            if (onset_dt - timedelta(hours=3)) <= ev_dt <= (onset_dt + timedelta(minutes=30)):
                if etype and ev["type"] != etype:
                    continue
                if comp and ev["component"] != comp:
                    continue
                out.append(ev)
        return out

    def _log_has(comp: str, keywords: tuple[str, ...]) -> bool:
        rec = log_recs.get(comp)
        if not rec:
            return False
        for entry in rec.data.get("entries", []):
            msg = str(entry.get("message", "")).lower()
            if any(k in msg for k in keywords):
                return True
        return False

    # Extract key metrics
    null_z = float(null_cust_rec.data["z_score"]) if null_cust_rec else 0.0
    null_cur = float(null_cust_rec.data["current_mean"]) if null_cust_rec else 0.0
    dup_z = float(dup_rec.data["z_score"]) if dup_rec else 0.0
    dup_cur = float(dup_rec.data["current_mean"]) if dup_rec else 0.0
    src_z = float(src_rows_rec.data["z_score"]) if src_rows_rec else 0.0
    src_pct = float(src_rows_rec.data["pct_change"]) if src_rows_rec else 0.0
    wh_cpu_cur = float(wh_cpu_rec.data["current_mean"]) if wh_cpu_rec else 0.0
    wh_cpu_z = float(wh_cpu_rec.data["z_score"]) if wh_cpu_rec else 0.0
    wh_q_cur = float(wh_q_rec.data["current_mean"]) if wh_q_rec else 0.0
    sib_z = float(sib_rec.data["z_score"]) if sib_rec else 0.0
    rev_pct = float(rev_rec.data["pct_change"]) if rev_rec else 0.0
    fresh_cur = float(fresh_rec.data["current_max"]) if fresh_rec else 0.0

    # Partition skew ratio
    part_rows = part_rec.data.get("rows", []) if part_rec else []
    part_avgs = [float(r["avg_lag"]) for r in part_rows] if part_rows else []
    top_part = part_rows[0]["component"] if part_rows else "orders_raw_p2"
    top_part_lag = part_avgs[0] if part_avgs else 0.0
    other_part_med = sorted(part_avgs[1:])[len(part_avgs[1:]) // 2] if len(part_avgs) > 1 else 1.0
    skew_ratio = top_part_lag / max(1.0, other_part_med)

    # Job fanout and failures
    job_runs = jobs_rec.data.get("runs", []) if jobs_rec else []
    job_failures = int(jobs_rec.data.get("failures", 0)) if jobs_rec else 0
    tx_ratios = [float(r["rows_out_in_ratio"]) for r in job_runs if r["job"] == "transform_orders"]
    max_tx_ratio = max(tx_ratios) if tx_ratios else 1.0

    # 5 initial hypotheses
    h1_for, h1_against = [], []
    h2_for, h2_against = [], []
    h3_for, h3_against = [], []
    h4_for, h4_against = [], []
    h5_for, h5_against = [], []

    # H1: Schema drift
    schema_changes = schema_rec.data.get("changes", []) if schema_rec else []
    recent_schema_changes = [
        sc for sc in schema_changes if (onset_dt - timedelta(hours=3)) <= _parse_iso(sc["ts"]) <= (onset_dt + timedelta(minutes=30))
    ]
    if null_cur > 0.25 and null_z > 8.0 and null_cust_rec:
        h1_for.append(null_cust_rec.evidence_id)
    elif null_cust_rec:
        h1_against.append(null_cust_rec.evidence_id)
    if recent_schema_changes and schema_rec:
        h1_for.append(schema_rec.evidence_id)
    elif schema_rec:
        h1_against.append(schema_rec.evidence_id)
    if _log_has("stg_orders", ("customer_id", "missing", "null")) and log_recs["stg_orders"]:
        h1_for.append(log_recs["stg_orders"].evidence_id)
    if _log_has("source_api", ("cust_id", "schema", "renamed")) and log_recs["source_api"]:
        h1_for.append(log_recs["source_api"].evidence_id)
    if _near_onset_events("schema_change") and changes_rec:
        h1_for.append(changes_rec.evidence_id)

    # H2: Code deploy / config change (e.g. join fan-out)
    near_deploys = _near_onset_events("deploy")
    near_configs = _near_onset_events("config")
    if dup_cur > 0.10 and dup_z > 8.0 and dup_rec:
        h2_for.append(dup_rec.evidence_id)
    elif dup_rec:
        h2_against.append(dup_rec.evidence_id)
    if max_tx_ratio > 1.35 and jobs_rec:
        h2_for.append(jobs_rec.evidence_id)
    elif jobs_rec:
        h2_against.append(jobs_rec.evidence_id)
    if near_deploys and changes_rec:
        h2_for.append(changes_rec.evidence_id)
    elif near_configs and changes_rec:
        # Weak config signal only
        h2_for.append(changes_rec.evidence_id)
    elif changes_rec:
        h2_against.append(changes_rec.evidence_id)
    if _log_has("fct_orders", ("fan", "duplicate", "cardinality")) and log_recs["fct_orders"]:
        h2_for.append(log_recs["fct_orders"].evidence_id)
    if rev_pct > 40.0 and rev_rec:
        h2_for.append(rev_rec.evidence_id)

    # H3: Kafka partition skew / consumer lag
    if skew_ratio >= 5.0 and top_part_lag >= 500.0 and part_rec:
        h3_for.append(part_rec.evidence_id)
    elif top_part_lag >= 40.0 and fresh_cur > 70.0 and part_rec:
        # Mild lag without severe single-partition skew
        h3_for.append(part_rec.evidence_id)
    elif part_rec:
        h3_against.append(part_rec.evidence_id)
    if fresh_cur > 600.0 and fresh_rec:
        h3_for.append(fresh_rec.evidence_id)
    elif fresh_cur > 70.0 and fresh_rec:
        h3_for.append(fresh_rec.evidence_id)
    elif fresh_rec:
        h3_against.append(fresh_rec.evidence_id)
    if _log_has("orders_raw", ("partition", "hot key", "skew")) and log_recs["orders_raw"]:
        h3_for.append(log_recs["orders_raw"].evidence_id)
    elif _log_has("orders_raw", ("rebalance", "oscillating")) and log_recs["orders_raw"]:
        h3_for.append(log_recs["orders_raw"].evidence_id)

    # H4: Upstream source outage/delay
    if src_pct < -60.0 and src_z < -5.0 and src_rows_rec:
        h4_for.append(src_rows_rec.evidence_id)
    elif src_rows_rec:
        h4_against.append(src_rows_rec.evidence_id)
    if src_pct < -60.0 and job_failures == 0 and jobs_rec:
        h4_for.append(jobs_rec.evidence_id)
    if src_pct < -60.0 and not near_deploys and not recent_schema_changes and changes_rec:
        h4_for.append(changes_rec.evidence_id)
    if _log_has("source_api", ("503", "outage", "unavailable", "0-byte")) and log_recs["source_api"]:
        h4_for.append(log_recs["source_api"].evidence_id)
    if src_pct < -60.0 and _log_has("ingest_orders", ("0 errors", "cleanly")) and log_recs["ingest_orders"]:
        h4_for.append(log_recs["ingest_orders"].evidence_id)

    # H5: Warehouse resource contention
    if wh_cpu_cur >= 85.0 and wh_cpu_z >= 4.0 and wh_cpu_rec:
        h5_for.append(wh_cpu_rec.evidence_id)
    elif wh_cpu_rec:
        h5_against.append(wh_cpu_rec.evidence_id)
    if wh_q_cur >= 10.0 and wh_q_rec:
        h5_for.append(wh_q_rec.evidence_id)
    elif wh_q_rec:
        h5_against.append(wh_q_rec.evidence_id)
    if sib_z >= 4.0 and sib_rec:
        h5_for.append(sib_rec.evidence_id)
    elif sib_rec:
        h5_against.append(sib_rec.evidence_id)
    if _log_has("warehouse", ("saturation", "ad-hoc", "queued")) and log_recs["warehouse"]:
        h5_for.append(log_recs["warehouse"].evidence_id)
    if _near_onset_events("infra", "warehouse") and changes_rec:
        h5_for.append(changes_rec.evidence_id)

    # Determine status for each hypothesis
    h1_strong = (null_cur > 0.25 and null_z > 8.0 and bool(recent_schema_changes))
    h2_strong = (dup_cur > 0.10 and max_tx_ratio > 1.35 and bool(near_deploys))
    h3_strong = (skew_ratio >= 5.0 and top_part_lag >= 500.0 and fresh_cur > 600.0)
    h4_strong = (src_pct < -60.0 and src_z < -5.0 and job_failures == 0 and not near_deploys and not recent_schema_changes)
    h5_strong = (wh_cpu_cur >= 85.0 and wh_q_cur >= 10.0 and sib_z >= 4.0)

    def _status(is_strong: bool, n_for: int, n_against: int, any_strong: bool) -> str:
        if is_strong:
            return "supported"
        if any_strong:
            return "refuted"
        # Ambiguous / weak case: keep hypotheses with mild evidence 'open', others 'refuted'
        if n_for >= 1 and n_against <= 2:
            return "open"
        return "refuted"

    any_strong = any([h1_strong, h2_strong, h3_strong, h4_strong, h5_strong])

    hypotheses = [
        Hypothesis(
            id="H1",
            category="schema_drift",
            statement="Upstream payload schema drift broke column mapping (e.g., customer_id -> cust_id) in stg_orders.",
            target_component="source_api",
            evidence_for=sorted(set(h1_for)),
            evidence_against=sorted(set(h1_against)),
            status=_status(h1_strong, len(h1_for), len(h1_against), any_strong),  # type: ignore[arg-type]
            confidence_notes=f"stg_orders.null_rate_customer_id={null_cur:.3f} (z={null_z}), recent_schema_changes={len(recent_schema_changes)}",
        ),
        Hypothesis(
            id="H2",
            category="code_deploy_config",
            statement="Recent deploy or config change in transform_orders introduced join fan-out or processing regression.",
            target_component="transform_orders",
            evidence_for=sorted(set(h2_for)),
            evidence_against=sorted(set(h2_against)),
            status=_status(h2_strong, len(h2_for), len(h2_against), any_strong),  # type: ignore[arg-type]
            confidence_notes=f"fct_orders.duplicate_rate={dup_cur:.3f} (z={dup_z}), max_tx_ratio={max_tx_ratio:.2f}, deploys={len(near_deploys)}, configs={len(near_configs)}",
        ),
        Hypothesis(
            id="H3",
            category="kafka_skew",
            statement="Kafka hot-partition skew or consumer lag on orders_raw delayed ingestion and breached freshness.",
            target_component="orders_raw",
            evidence_for=sorted(set(h3_for)),
            evidence_against=sorted(set(h3_against)),
            status=_status(h3_strong, len(h3_for), len(h3_against), any_strong),  # type: ignore[arg-type]
            confidence_notes=f"top_partition={top_part} avg_lag={top_part_lag:.1f}, skew_ratio={skew_ratio:.1f}x, max_freshness={fresh_cur:.1f}s",
        ),
        Hypothesis(
            id="H4",
            category="upstream_data",
            statement="External upstream source_api outage/supply drop reduced row volume with no internal job errors.",
            target_component="source_api",
            evidence_for=sorted(set(h4_for)),
            evidence_against=sorted(set(h4_against)),
            status=_status(h4_strong, len(h4_for), len(h4_against), any_strong),  # type: ignore[arg-type]
            confidence_notes=f"source_api.row_count pct_change={src_pct:+.1f}% (z={src_z}), job_failures={job_failures}",
        ),
        Hypothesis(
            id="H5",
            category="infra_resource",
            statement="Shared warehouse compute saturation (CPU/queue depth) slowed jobs across unrelated pipelines.",
            target_component="warehouse",
            evidence_for=sorted(set(h5_for)),
            evidence_against=sorted(set(h5_against)),
            status=_status(h5_strong, len(h5_for), len(h5_against), any_strong),  # type: ignore[arg-type]
            confidence_notes=f"warehouse_cpu={wh_cpu_cur:.1f}% (z={wh_cpu_z}), queue_depth={wh_q_cur:.1f}, sibling_dur_z={sib_z}",
        ),
    ]

    return InvestigationResult(
        incident=incident,
        mode=mode,  # type: ignore[arg-type]
        hypotheses=hypotheses,
        evidence=evidence,
        trace=trace,
        total_tool_calls=len(trace),
    )


def run_investigation(
    incident: Incident,
    gateway: ReadOnlyGateway,
    force_offline: bool = False,
) -> InvestigationResult:
    """Run Stage B using Claude if ANTHROPIC_API_KEY is present, else deterministic offline mode."""
    api_key = None if force_offline else get_anthropic_api_key()
    if api_key:
        try:
            return investigate_with_claude(
                incident=incident,
                gateway=gateway,
                api_key=api_key,
                model=get_anthropic_model(),
                max_steps=get_max_steps(),
            )
        except Exception:
            # Graceful fallback if API key is invalid or network unreachable
            pass
    return investigate_deterministic(incident=incident, gateway=gateway)
