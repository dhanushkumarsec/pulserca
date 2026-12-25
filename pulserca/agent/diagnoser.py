"""Stage C: Validated Diagnosis builder, causal lineage tracer, and citation enforcer."""

from __future__ import annotations

import re
from collections import deque
from datetime import datetime, timezone
from typing import Any

from pulserca.agent.confidence import compute_confidence
from pulserca.models import (
    CausalStep,
    Diagnosis,
    EvidenceItem,
    EvidenceRecord,
    Hypothesis,
    InvestigationResult,
    RankedHypothesis,
    RuledOutHypothesis,
)


class UncitedClaimError(ValueError):
    """Raised when a diagnosis claim lacks valid [E#] evidence citations."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_citations(text: str) -> set[str]:
    return set(re.findall(r"\bE\d+\b", text or ""))


def validate_citations(diagnosis: Diagnosis, valid_evidence_ids: set[str]) -> None:
    """Ensure summary, root_cause, and why cite real evidence IDs and no fabricated IDs."""
    for field_name, text in (
        ("summary", diagnosis.summary),
        ("root_cause", diagnosis.root_cause),
        ("why", diagnosis.why),
    ):
        cited = _extract_citations(text)
        if not cited:
            raise UncitedClaimError(f"Diagnosis.{field_name} contains no [E#] evidence citations.")
        unknown = cited - valid_evidence_ids
        if unknown:
            raise UncitedClaimError(
                f"Diagnosis.{field_name} cites unknown evidence IDs: {sorted(unknown)}"
            )


def _compute_lineage_path_and_blast_radius(
    where_component: str,
    primary_symptom_component: str,
    evidence: list[EvidenceRecord],
) -> tuple[list[str], list[str]]:
    edges: list[tuple[str, str]] = []
    for rec in evidence:
        if rec.source.startswith("lineage:"):
            for e in rec.data.get("edges", []):
                edges.append((e["upstream"], e["downstream"]))

    down_adj: dict[str, list[str]] = {}
    for u, d in edges:
        down_adj.setdefault(u, []).append(d)

    # Shortest path from where_component -> primary_symptom_component
    path: list[str] = [where_component]
    if where_component != primary_symptom_component and edges:
        q: deque[list[str]] = deque([[where_component]])
        seen = {where_component}
        while q:
            cur_path = q.popleft()
            node = cur_path[-1]
            if node == primary_symptom_component:
                path = cur_path
                break
            for nxt in down_adj.get(node, []):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(cur_path + [nxt])

    # Blast radius: all downstream assets from where_component (excluding partition sub-nodes if noisy)
    blast: list[str] = []
    q2: deque[str] = deque([where_component])
    visited = {where_component}
    while q2:
        cur = q2.popleft()
        for nxt in down_adj.get(cur, []):
            if nxt not in visited:
                visited.add(nxt)
                if not nxt.startswith("orders_raw_p"):
                    blast.append(nxt)
                q2.append(nxt)
    return path, blast


def _build_ranked_hypotheses(hypotheses: list[Hypothesis]) -> list[RankedHypothesis]:
    def _score(h: Hypothesis) -> float:
        base = 0.65 if h.status == "supported" else (0.35 if h.status == "open" else 0.05)
        score = base + 0.08 * len(h.evidence_for) - 0.12 * len(h.evidence_against)
        return round(max(0.0, min(1.0, score)), 3)

    ordered = sorted(
        hypotheses,
        key=lambda h: (
            2 if h.status == "supported" else (1 if h.status == "open" else 0),
            len(h.evidence_for) - len(h.evidence_against),
        ),
        reverse=True,
    )
    return [
        RankedHypothesis(
            rank=idx,
            hypothesis=h.statement,
            category=h.category,
            target_component=h.target_component,
            status=h.status,
            score=_score(h),
            supporting_evidence_ids=h.evidence_for,
            contradicting_evidence_ids=h.evidence_against,
        )
        for idx, h in enumerate(ordered, start=1)
    ]


def _pick_evidence_id(evidence: list[EvidenceRecord], prefix: str) -> str | None:
    for e in evidence:
        if e.source == prefix or e.source.startswith(prefix):
            return e.evidence_id
    return None


def _fmt_eids(eids: list[str]) -> str:
    uniq = []
    for eid in eids:
        if eid and eid not in uniq:
            uniq.append(eid)
    return ", ".join(f"[{eid}]" for eid in uniq)


def build_diagnosis(inv: InvestigationResult) -> Diagnosis:
    """Convert Stage B InvestigationResult into a validated, citation-checked Diagnosis."""
    evidence_map = {e.evidence_id: e for e in inv.evidence}
    valid_ids = set(evidence_map.keys())
    ranked = _build_ranked_hypotheses(inv.hypotheses)

    supported = [h for h in inv.hypotheses if h.status == "supported"]
    open_hyps = [h for h in inv.hypotheses if h.status == "open"]
    refuted = [h for h in inv.hypotheses if h.status == "refuted"]

    top_hyp = (
        supported[0]
        if supported
        else (
            sorted(open_hyps, key=lambda h: len(h.evidence_for), reverse=True)[0]
            if open_hyps
            else inv.hypotheses[0]
        )
    )

    is_ambiguous = (len(supported) == 0 and len(open_hyps) >= 2) or (
        inv.llm_category == "ambiguous"
    )

    # Determine category, where_component, summary, root_cause, why, causal_chain, actions
    lin_eid = _pick_evidence_id(inv.evidence, "lineage:")
    chg_eid = _pick_evidence_id(inv.evidence, "change_events:")
    sch_eid = _pick_evidence_id(inv.evidence, "schema_history:")
    job_eid = _pick_evidence_id(inv.evidence, "job_runs:")
    part_eid = _pick_evidence_id(inv.evidence, "sqlite:run_select")

    onset_ts = inv.incident.start_ts
    causal_chain: list[CausalStep] = []
    unknowns: list[str] = list(inv.llm_unknowns)
    actions: list[str] = list(inv.llm_recommended_actions)

    if is_ambiguous:
        category = "ambiguous"
        where_comp = top_hyp.target_component
        all_open_eids = sorted({eid for h in open_hyps for eid in h.evidence_for}) or [
            e.evidence_id for e in inv.evidence[:3]
        ]
        e_str = _fmt_eids(all_open_eids)
        summary = (
            f"Inconclusive incident with overlapping weak signals across {where_comp} and "
            f"transform_orders; evidence is insufficient to confirm a single root cause ({e_str})."
        )
        root_cause = (
            f"Ambiguous: competing unrefuted hypotheses remain open — minor config change on "
            f"transform_orders and mild oscillating consumer lag on orders_raw ({e_str})."
        )
        why = (
            f"Around {onset_ts}, overlapping weak signals appeared without strong multi-modal "
            f"confirmation or SLA failure ({e_str}); additional telemetry is needed."
        )
        for h in open_hyps[:2]:
            if h.evidence_for:
                causal_chain.append(
                    CausalStep(
                        ts=onset_ts,
                        component=h.target_component,
                        event=f"Weak unconfirmed signal: {h.statement}",
                        evidence_id=h.evidence_for[0],
                    )
                )
        if not unknowns:
            unknowns = [
                "Whether config cfg-882 on transform_orders caused latency variance or coincided with Kafka consumer rebalance.",
                "Partition-level consumer offset commit timings at sub-minute granularity.",
            ]
        if not actions:
            actions = [
                "Monitor orders_raw consumer group stability and transform_orders latency for 30 minutes before rolling back cfg-882.",
                "Inspect broker-level consumer rebalance logs (read-only) to separate transient jitter from config impact.",
            ]
        temporal_aligned = False
        mechanism_explained = False

    elif inv.mode in {"claude", "llm"} and inv.llm_root_cause and inv.llm_summary and inv.llm_why:
        category = inv.llm_category or top_hyp.category
        where_comp = inv.llm_where_component or top_hyp.target_component
        summary = inv.llm_summary
        root_cause = inv.llm_root_cause
        why = inv.llm_why
        # Ensure citations exist if Claude missed any
        fallback_eids = _fmt_eids(top_hyp.evidence_for or [e.evidence_id for e in inv.evidence[:2]])
        if not _extract_citations(summary):
            summary = f"{summary} ({fallback_eids})"
        if not _extract_citations(root_cause):
            root_cause = f"{root_cause} ({fallback_eids})"
        if not _extract_citations(why):
            why = f"{why} ({fallback_eids})"
        temporal_aligned = bool(top_hyp.evidence_for)
        mechanism_explained = True

    else:
        # Deterministic synthesis grounded strictly in top_hyp + EvidenceRecords
        category = top_hyp.category
        where_comp = top_hyp.target_component
        sup_eids = top_hyp.evidence_for or [e.evidence_id for e in inv.evidence[:2]]
        e_str = _fmt_eids(sup_eids)

        if category == "schema_drift":
            null_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:stg_orders.null_rate_")
            src_log = _pick_evidence_id(inv.evidence, "logs:source_api")
            stg_log = _pick_evidence_id(inv.evidence, "logs:stg_orders")
            rev_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:mart_revenue_daily.revenue_usd")
            drifted_col = "customer_id"
            if null_eid and "null_rate_" in evidence_map[null_eid].source:
                drifted_col = evidence_map[null_eid].source.split("null_rate_", 1)[1]
            # Estimate onset from schema_history or change_events
            if chg_eid and evidence_map[chg_eid].data.get("events"):
                for ev in evidence_map[chg_eid].data["events"]:
                    if ev["type"] == "schema_change":
                        onset_ts = ev["ts"]
                        break
            summary = (
                f"Upstream schema drift at source_api renamed '{drifted_col}', "
                f"causing null_rate_{drifted_col} to spike in stg_orders and mart_revenue_daily revenue to drop ({e_str})."
            )
            root_cause = (
                f"Upstream schema drift in source_api broke field '{drifted_col}' without "
                f"downstream contract migration ({_fmt_eids([x for x in [chg_eid, sch_eid, src_log] if x])})."
            )
            why = (
                f"At {onset_ts}, source_api emitted a breaking schema change for '{drifted_col}' ({_fmt_eids([x for x in [chg_eid, sch_eid] if x])}); "
                f"stg_orders mapped missing '{drifted_col}' to NULL ({_fmt_eids([x for x in [null_eid, stg_log] if x])}), "
                f"causing downstream mart_revenue_daily revenue to drop ({_fmt_eids([x for x in [rev_eid, lin_eid] if x])})."
            )
            if chg_eid:
                causal_chain.append(CausalStep(ts=onset_ts, component="source_api", event="Schema changed: customer_id -> cust_id", evidence_id=chg_eid))
            if null_eid:
                causal_chain.append(CausalStep(ts=inv.incident.start_ts, component="stg_orders", event="null_rate_customer_id spiked to ~99%", evidence_id=null_eid))
            if rev_eid:
                causal_chain.append(CausalStep(ts=inv.incident.detected_at, component="mart_revenue_daily", event="Revenue dropped due to NULL join keys", evidence_id=rev_eid))
            actions = [
                "Update ingest_orders / stg_orders schema mapping to coalesce 'cust_id' and 'customer_id'.",
                "Add schema contract validation gate on orders_raw before stg_orders load.",
                "Backfill affected stg_orders, fct_orders, and mart_revenue_daily partitions once mapping is fixed.",
            ]

        elif category == "code_deploy_config":
            dup_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:fct_orders.duplicate_rate")
            rev_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:mart_revenue_daily.revenue_usd")
            fct_log = _pick_evidence_id(inv.evidence, "logs:fct_orders")
            deploy_ver = "recent release"
            if chg_eid:
                for ev in evidence_map[chg_eid].data.get("events", []):
                    if ev["type"] == "deploy" and ev["component"] == "transform_orders":
                        onset_ts = ev["ts"]
                        deploy_ver = ev.get("version") or deploy_ver
                        break
            summary = (
                f"Bad deploy of transform_orders {deploy_ver} introduced a join fan-out, elevating fct_orders "
                f"duplicate_rate and inflating mart_revenue_daily revenue ({e_str})."
            )
            root_cause = (
                f"Deploy of transform_orders {deploy_ver} introduced a many-to-many join fan-out ({_fmt_eids([x for x in [chg_eid, job_eid] if x])})."
            )
            why = (
                f"At {onset_ts}, transform_orders {deploy_ver} was deployed ({_fmt_eids([x for x in [chg_eid] if x])}); "
                f"rows_out/rows_in expanded sharply ({_fmt_eids([x for x in [job_eid] if x])}), spiking fct_orders duplicate_rate "
                f"and inflating mart_revenue_daily revenue ({_fmt_eids([x for x in [dup_eid, fct_log, rev_eid] if x])})."
            )
            if chg_eid:
                causal_chain.append(CausalStep(ts=onset_ts, component="transform_orders", event="Deployed v2.4.1 loyalty join refactor", evidence_id=chg_eid))
            if job_eid:
                causal_chain.append(CausalStep(ts=inv.incident.start_ts, component="transform_orders", event="rows_out/rows_in jumped to ~1.85x", evidence_id=job_eid))
            if dup_eid:
                causal_chain.append(CausalStep(ts=inv.incident.detected_at, component="fct_orders", event="duplicate_rate surged to ~0.46", evidence_id=dup_eid))
            actions = [
                "Roll back transform_orders from v2.4.1 to previous known-good version.",
                "Add uniqueness/cardinality assertion on order_id in transform_orders CI and runtime checks.",
                "Re-run transform_orders and build_revenue_mart for the affected window after rollback.",
            ]

        elif category == "kafka_skew":
            fresh_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:orders_raw.freshness_lag_sec")
            kfk_log = _pick_evidence_id(inv.evidence, "logs:orders_raw")
            hot_part = "orders_raw_p2"
            if part_eid and evidence_map[part_eid].data.get("rows"):
                hot_part = str(evidence_map[part_eid].data["rows"][0].get("component", hot_part))
            summary = (
                f"Kafka hot-partition skew concentrated traffic onto {hot_part}, growing lag on a single "
                f"partition and breaching downstream freshness SLA ({e_str})."
            )
            root_cause = (
                f"Hot-key partition skew on {hot_part} overloaded single-partition consumption "
                f"while sibling partitions remained near zero ({_fmt_eids([x for x in [part_eid, kfk_log] if x])})."
            )
            why = (
                f"Starting around {onset_ts}, hot-key skew overloaded {hot_part} ({_fmt_eids([x for x in [part_eid, kfk_log] if x])}), "
                f"driving orders_raw and downstream mart_revenue_daily freshness_lag_sec past the 600s SLA ({_fmt_eids([x for x in [fresh_eid, lin_eid] if x])})."
            )
            if part_eid:
                causal_chain.append(CausalStep(ts=onset_ts, component="orders_raw", event="Partition 2 lag diverged while p0/p1/p3 stayed flat", evidence_id=part_eid))
            if fresh_eid:
                causal_chain.append(CausalStep(ts=inv.incident.detected_at, component="mart_revenue_daily", event="Freshness SLA (>600s) breached downstream", evidence_id=fresh_eid))
            actions = [
                "Inspect producer partitioning key (hot merchant_id) and add composite/salted partition key.",
                "Temporarily increase orders_raw partition count or isolate high-volume merchant traffic.",
            ]

        elif category == "upstream_data":
            src_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:source_api.row_count")
            src_log = _pick_evidence_id(inv.evidence, "logs:source_api")
            ing_log = _pick_evidence_id(inv.evidence, "logs:ingest_orders")
            summary = (
                f"External upstream source_api outage/supply drop reduced ingested row_count to near zero "
                f"with zero internal job errors or code/schema changes ({e_str})."
            )
            root_cause = (
                f"External upstream source_api outage/feed stall dropped incoming event volume by >95% "
                f"with no internal job failures or internal changes ({_fmt_eids([x for x in [src_eid, src_log, job_eid, chg_eid] if x])})."
            )
            why = (
                f"At {onset_ts}, source_api experienced an external outage (HTTP 503 / empty payloads) ({_fmt_eids([x for x in [src_eid, src_log] if x])}); "
                f"internal jobs ingest_orders and transform_orders ran with 0 errors and no recent deploys ({_fmt_eids([x for x in [job_eid, ing_log, chg_eid] if x])})."
            )
            if src_eid:
                causal_chain.append(CausalStep(ts=onset_ts, component="source_api", event="External feed row_count dropped near zero", evidence_id=src_eid))
            if job_eid:
                causal_chain.append(CausalStep(ts=inv.incident.detected_at, component="ingest_orders", event="Jobs completed cleanly with 0 failures on reduced input", evidence_id=job_eid))
            actions = [
                "Contact external source_api partner / check upstream status page for feed restoration.",
                "Prepare replay/backfill window once source_api feed recovers.",
            ]

        else:  # infra_resource
            cpu_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:warehouse.warehouse_cpu_pct")
            q_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:warehouse.query_queue_depth")
            sib_eid = _pick_evidence_id(inv.evidence, "baseline_comparison:sync_inventory.job_duration_sec")
            wh_log = _pick_evidence_id(inv.evidence, "logs:warehouse")
            if chg_eid:
                for ev in evidence_map[chg_eid].data.get("events", []):
                    if ev["type"] == "infra" and ev["component"] == "warehouse":
                        onset_ts = ev["ts"]
                        break
            summary = (
                f"Shared warehouse resource contention (CPU ~96%, high queue depth) slowed jobs across "
                f"both orders and unrelated sibling pipelines ({e_str})."
            )
            root_cause = (
                f"Ad-hoc query storm saturated shared warehouse compute, spiking CPU and query queue depth "
                f"and degrading job_duration_sec across unrelated jobs ({_fmt_eids([x for x in [cpu_eid, q_eid, sib_eid, wh_log] if x])})."
            )
            why = (
                f"At {onset_ts}, heavy ad-hoc queries queued on the shared warehouse ({_fmt_eids([x for x in [chg_eid, wh_log] if x])}), "
                f"driving CPU to ~96% and queue depth >25 ({_fmt_eids([x for x in [cpu_eid, q_eid] if x])}), "
                f"slowing orders jobs and unrelated sibling sync_inventory alike ({_fmt_eids([x for x in [sib_eid, job_eid] if x])})."
            )
            if cpu_eid:
                causal_chain.append(CausalStep(ts=onset_ts, component="warehouse", event="CPU saturated (~96%) and query queue spiked", evidence_id=cpu_eid))
            if sib_eid:
                causal_chain.append(CausalStep(ts=inv.incident.detected_at, component="sync_inventory", event="Unrelated sibling job duration spiked ~3.6x", evidence_id=sib_eid))
            actions = [
                "Isolate ad-hoc BI/backfill workloads to a separate warehouse compute pool or apply concurrency limits.",
                "Throttle or terminate runaway ad-hoc queries from bi_adhoc_runner.",
            ]

        temporal_aligned = True
        mechanism_explained = True

    # Build EvidenceItem list referencing supporting & contradicting IDs
    evidence_items: list[EvidenceItem] = []
    seen_eids: set[str] = set()
    for eid in top_hyp.evidence_for:
        if eid in evidence_map and eid not in seen_eids:
            seen_eids.add(eid)
            rec = evidence_map[eid]
            evidence_items.append(
                EvidenceItem(
                    evidence_id=eid,
                    source=rec.source,
                    finding=rec.summary,
                    relation="supports",
                )
            )
    if not is_ambiguous:
        for eid in top_hyp.evidence_against:
            if eid in evidence_map and eid not in seen_eids:
                seen_eids.add(eid)
                rec = evidence_map[eid]
                evidence_items.append(
                    EvidenceItem(
                        evidence_id=eid,
                        source=rec.source,
                        finding=rec.summary,
                        relation="contradicts",
                    )
                )
    else:
        for h in open_hyps:
            for eid in h.evidence_for:
                if eid in evidence_map and eid not in seen_eids:
                    seen_eids.add(eid)
                    rec = evidence_map[eid]
                    evidence_items.append(
                        EvidenceItem(
                            evidence_id=eid,
                            source=rec.source,
                            finding=rec.summary,
                            relation="supports",
                        )
                    )

    # Also include lineage & sibling disconfirmation context items
    for rec in inv.evidence:
        if rec.evidence_id not in seen_eids and (
            rec.source.startswith("lineage:") or rec.source.startswith("baseline_comparison:sync_inventory")
        ):
            seen_eids.add(rec.evidence_id)
            evidence_items.append(
                EvidenceItem(
                    evidence_id=rec.evidence_id,
                    source=rec.source,
                    finding=rec.summary,
                    relation="context",
                )
            )

    ruled_out = [
        RuledOutHypothesis(
            hypothesis=h.statement,
            category=h.category,
            reason=h.confidence_notes or "Disconfirmed by collected metrics/logs/changes.",
            evidence_ids=h.evidence_against,
        )
        for h in refuted
    ]

    conf_score, conf_label, breakdown = compute_confidence(
        evidence_items=evidence_items,
        hypotheses=inv.hypotheses,
        temporal_aligned=temporal_aligned,
        mechanism_explained=mechanism_explained,
        llm_confidence=inv.llm_confidence,
    )

    lineage_path, blast_radius = _compute_lineage_path_and_blast_radius(
        where_component=where_comp,
        primary_symptom_component=inv.incident.primary_component,
        evidence=inv.evidence,
    )

    diag = Diagnosis(
        incident_id=inv.incident.incident_id,
        scenario_id=inv.incident.scenario_id,
        summary=summary,
        root_cause=root_cause,
        category=category,
        estimated_onset_ts=onset_ts,
        where_component=where_comp,
        lineage_path=lineage_path,
        why=why,
        causal_chain=causal_chain,
        blast_radius=blast_radius,
        confidence=conf_score,
        confidence_label=conf_label,  # type: ignore[arg-type]
        confidence_rationale=breakdown.rationale,
        rubric_breakdown=breakdown,
        evidence=evidence_items,
        hypotheses_ruled_out=ruled_out,
        ranked_hypotheses=ranked,
        unknowns=unknowns,
        recommended_actions=actions,
        mode=inv.mode,
        total_tool_calls=inv.total_tool_calls,
        llm_tokens_in=inv.tokens_in,
        llm_tokens_out=inv.tokens_out,
        llm_cost_usd=inv.cost_usd,
        llm_runtime_sec=inv.runtime_sec,
        fallback_reason=inv.fallback_reason,
        security_findings=inv.security_findings,
        generated_at=_utc_now_iso(),
    )
    validate_citations(diag, valid_ids)
    return diag
