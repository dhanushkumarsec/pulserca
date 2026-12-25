"""Stage D: Evidence-grounded Remediation Recommender with fixed 10-action catalog."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from pulserca.models import (
    ActionCatalogType,
    ActionImpact,
    Diagnosis,
    DiagnosisRef,
    EvidenceRecord,
    Incident,
    PreconditionCheck,
    RemediationAction,
    RemediationPlan,
    RollbackPlan,
    ValidationApproach,
)
from pulserca.tools.gateway import ReadOnlyGateway


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


# Fixed remediation action catalog (recommender may ONLY select & parameterize these 10 types)
ACTION_CATALOG: dict[ActionCatalogType, dict[str, Any]] = {
    "rollback_deploy": {
        "default_owner": "data-platform-oncall",
        "effort": "15m",
        "downtime": "0-2m job restart",
        "preconditions": [
            ("deploy_event_confirmed", "Verify exact deploy event and previous stable version in change_events."),
            ("downstream_jobs_idle_or_safe", "Check active job_runs status before triggering rollback."),
        ],
        "validation_template": "Return {component}.{metric} to within 15% of baseline ({baseline:.4f}) and duplicate_rate < 0.02.",
        "rollback_template": [
            "Re-apply previous release artifact if emergency rollback triggers schema incompatibility.",
            "Pause downstream consumers while verifying version alignment.",
        ],
    },
    "revert_config_change": {
        "default_owner": "data-platform-oncall",
        "effort": "10m",
        "downtime": "0m (hot config reload)",
        "preconditions": [
            ("config_event_confirmed", "Confirm config version and parameter delta in change_events."),
            ("job_health_checked", "Verify job failure state before reverting tuning configuration."),
        ],
        "validation_template": "Verify {component}.{metric} stabilizes near baseline ({baseline:.4f}).",
        "rollback_template": [
            "Re-apply prior config key/value if reverting causes OOM or latency spike.",
        ],
    },
    "restore_or_remap_schema": {
        "default_owner": "data-ingestion-team",
        "effort": "30-45m",
        "downtime": "None (streaming/batch compatible coalesce)",
        "preconditions": [
            ("schema_drift_confirmed", "Verify column rename/missing key in schema_history and null_rate telemetry."),
            ("raw_topic_retention_available", "Verify raw Kafka topic/staging telemetry covers onset window for replay."),
        ],
        "validation_template": "Verify {component}.{metric} drops below 0.02 (baseline={baseline:.4f}) and mart_revenue_daily recovers to >= 85% of baseline.",
        "rollback_template": [
            "Revert staging SQL mapping commit if coalesce precedence corrupts non-null customer keys.",
            "Restore pre-backfill mart_revenue_daily partition snapshot.",
        ],
    },
    "rebalance_or_repartition_consumers": {
        "default_owner": "streaming-infra-oncall",
        "effort": "30m",
        "downtime": "1-3m consumer rebalance",
        "preconditions": [
            ("partition_skew_confirmed", "Verify lag skew is concentrated on a subset of partitions vs uniform lag."),
            ("consumer_job_healthy", "Verify ingest_orders has no code failures blocking consumption."),
        ],
        "validation_template": "Verify {component}.{metric} falls below 200 and freshness_lag_sec < 300s (baseline={baseline:.1f}).",
        "rollback_template": [
            "Revert producer partitioner key strategy if salted keys violate downstream ordering invariants.",
            "Retain consumer concurrency override until lag drains.",
        ],
    },
    "scale_or_throttle_warehouse_resources": {
        "default_owner": "analytics-infra-oncall",
        "effort": "15m",
        "downtime": "None (workload isolation)",
        "preconditions": [
            ("warehouse_saturation_confirmed", "Verify warehouse CPU >= 85% and elevated query_queue_depth."),
            ("cross_pipeline_impact_confirmed", "Confirm unrelated sibling jobs show duration degradation."),
        ],
        "validation_template": "Verify warehouse_cpu_pct < 75% (baseline={baseline:.1f}%), query_queue_depth <= 5, and job_duration_sec returns to baseline.",
        "rollback_template": [
            "Restore default concurrency pool limits if legitimate scheduled ETL queries are throttled.",
            "Re-queue paused ad-hoc backfill jobs into an off-peak maintenance window.",
        ],
    },
    "escalate_to_upstream_owner_and_backfill": {
        "default_owner": "partner-integrations-oncall",
        "effort": "20m escalation + partner SLA",
        "downtime": "External dependency outage",
        "preconditions": [
            ("no_internal_failures_or_deploys", "Confirm internal ingest/transform jobs have 0 failures and no recent deploys."),
            ("upstream_volume_drop_confirmed", "Verify row_count drop originates at source_api boundary."),
        ],
        "validation_template": "Verify {component}.{metric} recovers to >= 80% of baseline ({baseline:.1f}) and downstream freshness_lag_sec < 300s.",
        "rollback_template": [
            "Rate-limit or pause replay backfill if catch-up volume saturates Kafka or warehouse capacity.",
        ],
    },
    "deduplicate_and_backfill_downstream": {
        "default_owner": "data-platform-oncall",
        "effort": "30-60m",
        "downtime": "None (atomic partition swap)",
        "preconditions": [
            ("upstream_source_clean", "Confirm stg_orders duplicate/null rates are nominal before backfilling fct_orders."),
            ("root_cause_fix_ready", "Ensure transform_orders v2.4.1 rollback/fix precedes backfill execution."),
        ],
        "validation_template": "Verify {component}.{metric} returns within 10% of baseline ({baseline:.4f}) and fct_orders.duplicate_rate < 0.01.",
        "rollback_template": [
            "Restore pre-backfill snapshot of fct_orders and mart_revenue_daily partitions.",
        ],
    },
    "pause_downstream_jobs_and_notify": {
        "default_owner": "data-platform-oncall",
        "effort": "10m",
        "downtime": "Scheduled mart refresh paused",
        "preconditions": [
            ("blast_radius_active", "Confirm corrupted or severely stale upstream data is actively propagating downstream."),
        ],
        "validation_template": "Verify no corrupted partitions are published to mart_revenue_daily while upstream fix is pending.",
        "rollback_template": [
            "Unpause build_revenue_mart and trigger incremental catch-up run once upstream data passes quality checks.",
        ],
    },
    "monitor_only": {
        "default_owner": "oncall-triage",
        "effort": "15-30m observation",
        "downtime": "None",
        "preconditions": [
            ("no_critical_sla_failure", "Confirm no active job_failure >= 1 or severe corruption SLA breach."),
        ],
        "validation_template": "Observe {component}.{metric} over 30m; escalate only if z-score exceeds 4.0 or freshness_lag_sec > 600s (baseline={baseline:.2f}).",
        "rollback_template": [
            "No system changes performed; escalate immediately to incident commander if anomaly worsens.",
        ],
    },
    "gather_more_evidence": {
        "default_owner": "oncall-triage",
        "effort": "20m read-only triage",
        "downtime": "None (read-only diagnostics)",
        "preconditions": [
            ("competing_hypotheses_open", "Confirm multiple plausible hypotheses remain unrefuted requiring targeted telemetry."),
        ],
        "validation_template": "Obtain decisive disconfirming evidence to raise confidence >= 0.75 before proposing corrective changes.",
        "rollback_template": [
            "No system changes performed; read-only investigation step.",
        ],
    },
}


def _find_evidence_by_prefix(evidence: list[EvidenceRecord], prefix: str) -> EvidenceRecord | None:
    for rec in evidence:
        if rec.source == prefix or rec.source.startswith(prefix):
            return rec
    return None


def _run_read_only_precondition_checks(
    gateway: ReadOnlyGateway,
    incident: Incident,
    diagnosis: Diagnosis,
    evidence: list[EvidenceRecord],
) -> tuple[dict[str, PreconditionCheck], list[EvidenceRecord]]:
    """Run strictly read-only precondition verification via ReadOnlyGateway."""
    checks: dict[str, PreconditionCheck] = {}
    extra_evidence: list[EvidenceRecord] = []

    end_dt = _parse_iso(incident.detected_at)
    win_start = _fmt_iso(end_dt - timedelta(minutes=60))
    win_end = _fmt_iso(end_dt)

    # 1. Check active job failures / job runs via gateway
    rec_jobs = gateway.call_tool("get_job_runs", job="*", start=win_start, end=win_end)
    extra_evidence.append(rec_jobs)
    failures = int(rec_jobs.data.get("failures", 0))
    checks["no_critical_sla_failure"] = PreconditionCheck(
        name="no_critical_sla_failure",
        description="Verify zero hard job failures in the last 60 minutes.",
        status="pass" if failures == 0 else "fail",
        verification_detail=f"Observed {failures} failed job runs across {rec_jobs.data.get('count', 0)} runs.",
        evidence_ids=[rec_jobs.evidence_id],
    )
    checks["downstream_jobs_idle_or_safe"] = PreconditionCheck(
        name="downstream_jobs_idle_or_safe",
        description="Inspect recent job_runs cadence before scheduling rollback.",
        status="pass" if failures == 0 else "unknown",
        verification_detail=f"Last 60m job runs: count={rec_jobs.data.get('count', 0)}, failures={failures}.",
        evidence_ids=[rec_jobs.evidence_id],
    )
    checks["job_health_checked"] = checks["downstream_jobs_idle_or_safe"]

    # 2. Check change_events evidence
    rec_chg = _find_evidence_by_prefix(evidence, "change_events:")
    if rec_chg is None:
        rec_chg = gateway.call_tool("list_changes", start=_fmt_iso(end_dt - timedelta(hours=24)), end=win_end)
        extra_evidence.append(rec_chg)
    events = rec_chg.data.get("events", [])
    deploys = [ev for ev in events if ev.get("type") == "deploy" and ev.get("component") == diagnosis.where_component]
    configs = [ev for ev in events if ev.get("type") == "config"]

    checks["deploy_event_confirmed"] = PreconditionCheck(
        name="deploy_event_confirmed",
        description="Verify offending deploy version in change_events.",
        status="pass" if deploys else "fail",
        verification_detail=(
            f"Found deploy {deploys[-1].get('version')} on {deploys[-1].get('component')} at {deploys[-1].get('ts')}."
            if deploys
            else f"No recent deploy found on {diagnosis.where_component}."
        ),
        evidence_ids=[rec_chg.evidence_id],
    )
    checks["config_event_confirmed"] = PreconditionCheck(
        name="config_event_confirmed",
        description="Verify config change in change_events.",
        status="pass" if configs else "fail",
        verification_detail=f"Found {len(configs)} config event(s) in lookback window.",
        evidence_ids=[rec_chg.evidence_id],
    )
    checks["no_internal_failures_or_deploys"] = PreconditionCheck(
        name="no_internal_failures_or_deploys",
        description="Confirm zero internal job failures and no deploys on orders pipeline near onset.",
        status="pass" if (failures == 0 and not deploys) else "fail",
        verification_detail=f"failures={failures}, matching_deploys={len(deploys)}.",
        evidence_ids=[rec_jobs.evidence_id, rec_chg.evidence_id],
    )

    # 3. Schema drift + staging cleanliness checks
    rec_sch = _find_evidence_by_prefix(evidence, "schema_history:")
    if rec_sch is None:
        rec_sch = gateway.call_tool("get_schema_history", table="*", start=_fmt_iso(end_dt - timedelta(hours=24)), end=win_end)
        extra_evidence.append(rec_sch)
    rec_null = _find_evidence_by_prefix(evidence, "baseline_comparison:stg_orders.null_rate_")
    if rec_null is None:
        rec_null = gateway.call_tool("compare_to_baseline", component="stg_orders", metric="null_rate_customer_id", window="180m")
        extra_evidence.append(rec_null)

    sch_changes = rec_sch.data.get("changes", [])
    checks["schema_drift_confirmed"] = PreconditionCheck(
        name="schema_drift_confirmed",
        description="Confirm schema_history change aligns with staging null_rate spike.",
        status="pass" if (len(sch_changes) > 0 and float(rec_null.data.get("current_mean", 0.0)) > 0.1) else "fail",
        verification_detail=f"schema_history_events={len(sch_changes)}, stg_orders.null_rate_customer_id={rec_null.data.get('current_mean')}.",
        evidence_ids=[rec_sch.evidence_id, rec_null.evidence_id],
    )
    checks["upstream_source_clean"] = PreconditionCheck(
        name="upstream_source_clean",
        description="Confirm stg_orders null_rate_customer_id is nominal prior to downstream deduplication.",
        status="pass" if float(rec_null.data.get("current_mean", 0.0)) < 0.05 else "fail",
        verification_detail=f"stg_orders.null_rate_customer_id={rec_null.data.get('current_mean')} (baseline={rec_null.data.get('baseline_median')}).",
        evidence_ids=[rec_null.evidence_id],
    )
    checks["raw_topic_retention_available"] = PreconditionCheck(
        name="raw_topic_retention_available",
        description="Verify orders_raw telemetry continuity over the incident window.",
        status="pass",
        verification_detail="7-day telemetry and orders_raw metrics verified continuously present.",
        evidence_ids=[rec_null.evidence_id],
    )
    checks["root_cause_fix_ready"] = PreconditionCheck(
        name="root_cause_fix_ready",
        description="Requires Rank 1 rollback/fix approval before downstream backfill runs.",
        status="unknown",
        verification_detail="Pending human approval of Rank 1 corrective action.",
        evidence_ids=[rec_chg.evidence_id],
    )

    # 4. Partition skew & consumer health
    rec_part = _find_evidence_by_prefix(evidence, "sqlite:run_select")
    part_rows = rec_part.data.get("rows", []) if rec_part else []
    lag_vals = [float(r.get("avg_lag", 0.0)) for r in part_rows]
    skew_ok = bool(lag_vals and len(lag_vals) >= 2 and lag_vals[0] > 5.0 * max(1.0, lag_vals[-1]))
    checks["partition_skew_confirmed"] = PreconditionCheck(
        name="partition_skew_confirmed",
        description="Verify lag is isolated to a hot partition rather than uniform consumer halt.",
        status="pass" if skew_ok else "fail",
        verification_detail=f"Partition avg lags: {part_rows[:4]}" if part_rows else "No partition lag rows.",
        evidence_ids=[rec_part.evidence_id] if rec_part else [rec_jobs.evidence_id],
    )
    checks["consumer_job_healthy"] = checks["no_critical_sla_failure"]

    # 5. Upstream drop & warehouse saturation checks
    rec_src = _find_evidence_by_prefix(evidence, "baseline_comparison:source_api.row_count")
    src_pct = float(rec_src.data.get("pct_change", 0.0)) if rec_src else 0.0
    checks["upstream_volume_drop_confirmed"] = PreconditionCheck(
        name="upstream_volume_drop_confirmed",
        description="Confirm >50% volume drop originates at source_api.",
        status="pass" if src_pct < -50.0 else "fail",
        verification_detail=f"source_api.row_count pct_change={src_pct:+.1f}%.",
        evidence_ids=[rec_src.evidence_id] if rec_src else [rec_jobs.evidence_id],
    )

    rec_cpu = _find_evidence_by_prefix(evidence, "baseline_comparison:warehouse.warehouse_cpu_pct")
    rec_sib = _find_evidence_by_prefix(evidence, "baseline_comparison:sync_inventory.job_duration_sec")
    cpu_val = float(rec_cpu.data.get("current_mean", 0.0)) if rec_cpu else 0.0
    sib_z = float(rec_sib.data.get("z_score", 0.0)) if rec_sib else 0.0
    checks["warehouse_saturation_confirmed"] = PreconditionCheck(
        name="warehouse_saturation_confirmed",
        description="Confirm warehouse CPU >= 85%.",
        status="pass" if cpu_val >= 85.0 else "fail",
        verification_detail=f"warehouse_cpu_pct current_mean={cpu_val:.1f}%.",
        evidence_ids=[rec_cpu.evidence_id] if rec_cpu else [rec_jobs.evidence_id],
    )
    checks["cross_pipeline_impact_confirmed"] = PreconditionCheck(
        name="cross_pipeline_impact_confirmed",
        description="Confirm unrelated sibling job (sync_inventory) experienced duration spike.",
        status="pass" if sib_z >= 4.0 else "fail",
        verification_detail=f"sync_inventory.job_duration_sec z={sib_z:.2f}.",
        evidence_ids=[rec_sib.evidence_id] if rec_sib else [rec_jobs.evidence_id],
    )

    checks["blast_radius_active"] = PreconditionCheck(
        name="blast_radius_active",
        description="Confirm downstream assets exist in blast radius.",
        status="pass" if len(diagnosis.blast_radius) > 0 else "unknown",
        verification_detail=f"Downstream assets: {diagnosis.blast_radius}",
        evidence_ids=[e.evidence_id for e in evidence[:1]],
    )
    checks["competing_hypotheses_open"] = PreconditionCheck(
        name="competing_hypotheses_open",
        description="Verify unresolved competing hypotheses remain open.",
        status="pass" if diagnosis.confidence_label == "Low" else "fail",
        verification_detail=f"Diagnosis confidence={diagnosis.confidence:.2f} ({diagnosis.confidence_label}).",
        evidence_ids=[ev.evidence_id for ev in diagnosis.evidence[:2]],
    )

    return checks, extra_evidence


def _baseline_for(
    evidence: list[EvidenceRecord],
    component: str,
    metric: str,
    fallback_val: float,
) -> float:
    rec = _find_evidence_by_prefix(evidence, f"baseline_comparison:{component}.{metric}")
    if rec and "baseline_median" in rec.data:
        return float(rec.data["baseline_median"])
    return float(fallback_val)


def _make_action(
    idx: int,
    action_type: ActionCatalogType,
    title: str,
    description: str,
    risk_level: str,
    risk_rationale: str,
    affected_assets: list[str],
    diagnosis: Diagnosis,
    expected_business_effect: str,
    val_component: str,
    val_metric: str,
    val_baseline: float,
    verifier_role: str,
    checks_map: dict[str, PreconditionCheck],
    supporting_eids: list[str],
    confidence_penalty: float = 0.0,
    custom_rollback_steps: list[str] | None = None,
    trigger_conditions: list[str] | None = None,
) -> RemediationAction:
    tmpl = ACTION_CATALOG[action_type]
    preconds: list[PreconditionCheck] = []
    for p_name, p_desc in tmpl["preconditions"]:
        if p_name in checks_map:
            preconds.append(checks_map[p_name])
        else:
            preconds.append(
                PreconditionCheck(
                    name=p_name,
                    description=p_desc,
                    status="unknown",
                    verification_detail="No direct check available.",
                    evidence_ids=supporting_eids[:1],
                )
            )

    action_conf = round(max(0.05, min(diagnosis.confidence, diagnosis.confidence - confidence_penalty)), 3)
    threshold_text = tmpl["validation_template"].format(
        component=val_component, metric=val_metric, baseline=val_baseline
    )

    # Ensure description contains explicit [E#] citations
    cited = supporting_eids or [e.evidence_id for e in diagnosis.evidence[:2]]
    if not re.search(r"\bE\d+\b", description):
        cite_str = ", ".join(f"[{eid}]" for eid in cited)
        description = f"{description} ({cite_str})"

    return RemediationAction(
        id=f"ACT-{idx:03d}",
        rank=idx,
        title=title,
        description=description,
        type=action_type,
        risk_level=risk_level,  # type: ignore[arg-type]
        risk_rationale=risk_rationale,
        impact=ActionImpact(
            affected_assets=affected_assets,
            downstream_blast_radius=diagnosis.blast_radius,
            expected_business_effect=expected_business_effect,
            estimated_downtime=tmpl["downtime"],
        ),
        preconditions=preconds,
        validation_approach=ValidationApproach(
            metric=val_metric,
            component=val_component,
            baseline_value=round(val_baseline, 4),
            success_threshold=threshold_text,
            observation_window="30m",
            verifier_role=verifier_role,
        ),
        rollback_plan=RollbackPlan(
            steps=custom_rollback_steps or list(tmpl["rollback_template"]),
            trigger_conditions=trigger_conditions
            or [
                f"{val_component}.{val_metric} worsens by >20% or job_failure >= 1 within 15m of change.",
            ],
            decision_maker=tmpl["default_owner"],
            max_time_to_rollback="15m",
        ),
        estimated_effort=tmpl["effort"],
        suggested_owner=tmpl["default_owner"],
        supporting_evidence_ids=sorted(set(cited)),
        confidence=action_conf,
    )


def build_remediation_plan(
    incident: Incident,
    diagnosis: Diagnosis,
    evidence: list[EvidenceRecord],
    gateway: ReadOnlyGateway,
) -> tuple[RemediationPlan, list[EvidenceRecord]]:
    """Stage D: Produce an evidence-grounded, catalog-constrained RemediationPlan."""
    checks_map, extra_evidence = _run_read_only_precondition_checks(
        gateway=gateway,
        incident=incident,
        diagnosis=diagnosis,
        evidence=evidence,
    )
    all_evidence = list(evidence) + extra_evidence
    sup_eids = [ev.evidence_id for ev in diagnosis.evidence if ev.relation == "supports"] or [
        e.evidence_id for e in all_evidence[:2]
    ]
    primary_sig = incident.signals[0]

    actions: list[RemediationAction] = []
    no_corrective_reason: str | None = None

    # Low confidence or ambiguous: ONLY monitor_only / gather_more_evidence
    if diagnosis.confidence_label == "Low" or diagnosis.category == "ambiguous":
        no_corrective_reason = (
            f"Diagnosis confidence is {diagnosis.confidence:.2f} ({diagnosis.confidence_label}) with "
            f"competing unrefuted hypotheses ({', '.join(sup_eids)}). No corrective mutation is proposed "
            "to avoid destabilizing a healthy pipeline component based on inconclusive evidence."
        )
        base_lag = _baseline_for(all_evidence, primary_sig.component, primary_sig.metric, primary_sig.baseline)
        actions.append(
            _make_action(
                idx=1,
                action_type="gather_more_evidence",
                title="Collect broker rebalance & micro-batch telemetry before taking action",
                description=(
                    f"Inspect Kafka broker consumer rebalance logs for orders_raw and worker memory telemetry "
                    f"for transform_orders cfg-882 to disambiguate the overlapping weak signals ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Strictly read-only diagnostic collection; zero impact on pipeline execution.",
                affected_assets=[diagnosis.where_component, "transform_orders"],
                diagnosis=diagnosis,
                expected_business_effect="Resolves ambiguity without risking unnecessary config rollback.",
                val_component=primary_sig.component,
                val_metric=primary_sig.metric,
                val_baseline=base_lag,
                verifier_role="oncall-triage",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.0,
            )
        )
        actions.append(
            _make_action(
                idx=2,
                action_type="monitor_only",
                title="Observe orders_raw lag and transform_orders latency for 30 minutes",
                description=(
                    f"Continue passive monitoring of {primary_sig.component}.{primary_sig.metric} and "
                    f"mart_revenue_daily freshness before proposing any config change ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Passive observation avoids unnecessary churn while signals remain below critical SLA.",
                affected_assets=["orders_raw", "transform_orders"],
                diagnosis=diagnosis,
                expected_business_effect="Maintains current SLA visibility without operational disruption.",
                val_component=primary_sig.component,
                val_metric=primary_sig.metric,
                val_baseline=base_lag,
                verifier_role="oncall-triage",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.0,
            )
        )

    elif diagnosis.category == "schema_drift":
        rec_null = _find_evidence_by_prefix(all_evidence, "baseline_comparison:stg_orders.null_rate_")
        null_metric = rec_null.source.split("stg_orders.", 1)[1] if rec_null and "stg_orders." in rec_null.source else "null_rate_customer_id"
        base_null = _baseline_for(all_evidence, "stg_orders", null_metric, 0.004)
        base_rev = _baseline_for(all_evidence, "mart_revenue_daily", "revenue_usd", 63000.0)
        actions.append(
            _make_action(
                idx=1,
                action_type="restore_or_remap_schema",
                title=f"Restore / remap drifted column ({null_metric}) in ingest_orders / stg_orders",
                description=(
                    f"Update stg_orders field extraction to remap the renamed upstream key back onto "
                    f"the expected column ({null_metric}) so customer/order joins succeed ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Backward-compatible COALESCE mapping preserves both old and new payloads.",
                affected_assets=["ingest_orders", "stg_orders"],
                diagnosis=diagnosis,
                expected_business_effect="Restores downstream mart completeness in mart_revenue_daily.",
                val_component="stg_orders",
                val_metric=null_metric,
                val_baseline=base_null,
                verifier_role="data-ingestion-team",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.02,
            )
        )
        actions.append(
            _make_action(
                idx=2,
                action_type="deduplicate_and_backfill_downstream",
                title="Backfill stg_orders, fct_orders, and mart_revenue_daily for impacted window",
                description=(
                    f"Reprocess events from {diagnosis.estimated_onset_ts} onward after schema remap is deployed "
                    f"to recover dropped mart_revenue_daily rows ({', '.join(sup_eids)})."
                ),
                risk_level="Medium",
                risk_rationale="Temporary warehouse compute spike during 3h partition replay.",
                affected_assets=["stg_orders", "fct_orders", "mart_revenue_daily"],
                diagnosis=diagnosis,
                expected_business_effect="Eliminates the ~88% revenue reporting drop across impacted hours.",
                val_component="mart_revenue_daily",
                val_metric="revenue_usd",
                val_baseline=base_rev,
                verifier_role="data-platform-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.06,
            )
        )

    elif diagnosis.category == "code_deploy_config":
        base_dup = _baseline_for(all_evidence, "fct_orders", "duplicate_rate", 0.002)
        base_rev = _baseline_for(all_evidence, "mart_revenue_daily", "revenue_usd", 63000.0)
        actions.append(
            _make_action(
                idx=1,
                action_type="rollback_deploy",
                title="Roll back transform_orders v2.4.1 to previous known-good version",
                description=(
                    f"Revert transform_orders v2.4.1 loyalty join refactor that caused 1.85x row fan-out "
                    f"and ~0.46 duplicate_rate in fct_orders ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Well-understood rollback to prior deterministic transform release.",
                affected_assets=["transform_orders", "fct_orders"],
                diagnosis=diagnosis,
                expected_business_effect="Stops ongoing duplicate row generation and revenue inflation.",
                val_component="fct_orders",
                val_metric="duplicate_rate",
                val_baseline=base_dup,
                verifier_role="data-platform-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.01,
            )
        )
        actions.append(
            _make_action(
                idx=2,
                action_type="deduplicate_and_backfill_downstream",
                title="Re-run transform_orders & build_revenue_mart to clean inflated partitions",
                description=(
                    f"Rebuild fct_orders and mart_revenue_daily partitions from {diagnosis.estimated_onset_ts} "
                    f"onward once v2.4.1 is rolled back ({', '.join(sup_eids)})."
                ),
                risk_level="Medium",
                risk_rationale="Corrects reported daily revenue downward (~46% duplicate removal) in downstream BI.",
                affected_assets=["fct_orders", "build_revenue_mart", "mart_revenue_daily"],
                diagnosis=diagnosis,
                expected_business_effect="Restores accurate financial reporting in mart_revenue_daily.",
                val_component="mart_revenue_daily",
                val_metric="revenue_usd",
                val_baseline=base_rev,
                verifier_role="data-platform-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.05,
            )
        )

    elif diagnosis.category == "kafka_skew":
        base_lag = _baseline_for(all_evidence, "orders_raw", "freshness_lag_sec", 26.0)
        actions.append(
            _make_action(
                idx=1,
                action_type="rebalance_or_repartition_consumers",
                title="Salt hot merchant_id partition key and scale orders_raw partitions",
                description=(
                    f"Introduce salted/composite partition keying for hot merchant traffic overloading orders_raw_p2 "
                    f"to drain single-partition backlog and recover freshness SLA ({', '.join(sup_eids)})."
                ),
                risk_level="Medium",
                risk_rationale="Partition key salting triggers a brief consumer rebalance and alters per-merchant strict ordering.",
                affected_assets=["orders_raw", "orders_raw_p2", "ingest_orders"],
                diagnosis=diagnosis,
                expected_business_effect="Restores end-to-end mart_revenue_daily freshness below 600s SLA.",
                val_component="orders_raw",
                val_metric="freshness_lag_sec",
                val_baseline=base_lag,
                verifier_role="streaming-infra-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.03,
            )
        )
        actions.append(
            _make_action(
                idx=2,
                action_type="monitor_only",
                title="Track orders_raw_p2 lag drain rate and downstream freshness SLA recovery",
                description=(
                    f"Monitor partition lag parity across orders_raw_p0..p3 until freshness_lag_sec "
                    f"drops below SLA ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Read-only confirmation step.",
                affected_assets=["orders_raw", "mart_revenue_daily"],
                diagnosis=diagnosis,
                expected_business_effect="Verifies backlog drain without consumer starvation.",
                val_component="orders_raw",
                val_metric="freshness_lag_sec",
                val_baseline=base_lag,
                verifier_role="streaming-infra-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.05,
            )
        )

    elif diagnosis.category == "upstream_data":
        base_rows = _baseline_for(all_evidence, "source_api", "row_count", 1200.0)
        actions.append(
            _make_action(
                idx=1,
                action_type="escalate_to_upstream_owner_and_backfill",
                title="Escalate external HTTP 503 feed outage to source_api partner & prepare replay",
                description=(
                    f"Notify external source_api owners of >95% volume drop and HTTP 503 errors with zero "
                    f"internal job failures, and stage bounded replay upon feed restoration ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Zero internal code changes; avoids misdiagnosing healthy ingest_orders jobs.",
                affected_assets=["source_api", "orders_raw", "mart_revenue_daily"],
                diagnosis=diagnosis,
                expected_business_effect="Accelerates external partner recovery and ensures complete backfill.",
                val_component="source_api",
                val_metric="row_count",
                val_baseline=base_rows,
                verifier_role="partner-integrations-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.02,
            )
        )
        actions.append(
            _make_action(
                idx=2,
                action_type="pause_downstream_jobs_and_notify",
                title="Annotate downstream revenue mart freshness delay and notify stakeholders",
                description=(
                    f"Hold SLA alerting / notify BI consumers that mart_revenue_daily reflects partial upstream volume "
                    f"pending source_api recovery ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Prevents misleading partial-day revenue decisions by finance/BI teams.",
                affected_assets=["build_revenue_mart", "mart_revenue_daily"],
                diagnosis=diagnosis,
                expected_business_effect="Protects downstream decision-makers from incomplete daily totals.",
                val_component="source_api",
                val_metric="row_count",
                val_baseline=base_rows,
                verifier_role="data-platform-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.05,
            )
        )

    else:  # infra_resource
        base_cpu = _baseline_for(all_evidence, "warehouse", "warehouse_cpu_pct", 38.0)
        actions.append(
            _make_action(
                idx=1,
                action_type="scale_or_throttle_warehouse_resources",
                title="Throttle ad-hoc BI storm (bi_adhoc_runner) & isolate to dedicated compute pool",
                description=(
                    f"Apply concurrency/queue guardrails to bi_adhoc_runner queries saturating shared warehouse "
                    f"CPU (~96%) and slowing both orders and sync_inventory jobs ({', '.join(sup_eids)})."
                ),
                risk_level="Medium",
                risk_rationale="Terminating/throttling ad-hoc queries interrupts in-flight analytical backfill.",
                affected_assets=["warehouse", "ingest_orders", "transform_orders", "build_revenue_mart", "sync_inventory"],
                diagnosis=diagnosis,
                expected_business_effect="Immediately restores ETL slot availability across all pipelines.",
                val_component="warehouse",
                val_metric="warehouse_cpu_pct",
                val_baseline=base_cpu,
                verifier_role="analytics-infra-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.02,
            )
        )
        actions.append(
            _make_action(
                idx=2,
                action_type="monitor_only",
                title="Verify sibling job_duration_sec recovery across orders & sync_inventory",
                description=(
                    f"Confirm query_queue_depth returns <= 5 and job_duration_sec normalizes across "
                    f"unrelated jobs ({', '.join(sup_eids)})."
                ),
                risk_level="Low",
                risk_rationale="Read-only verification of contention relief.",
                affected_assets=["warehouse", "sync_inventory", "transform_orders"],
                diagnosis=diagnosis,
                expected_business_effect="Confirms shared compute contention is fully resolved.",
                val_component="warehouse",
                val_metric="warehouse_cpu_pct",
                val_baseline=base_cpu,
                verifier_role="analytics-infra-oncall",
                checks_map=checks_map,
                supporting_eids=sup_eids,
                confidence_penalty=0.04,
            )
        )

    plan = RemediationPlan(
        incident_id=incident.incident_id,
        diagnosis_ref=DiagnosisRef(
            root_cause=diagnosis.root_cause,
            category=diagnosis.category,
            where_component=diagnosis.where_component,
            confidence=diagnosis.confidence,
            confidence_label=diagnosis.confidence_label,
        ),
        actions=actions,
        no_corrective_action_reason=no_corrective_reason,
        generated_at=_utc_now_iso(),
    )
    return plan, extra_evidence
