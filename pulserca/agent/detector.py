"""Stage A: Statistical & SLA anomaly detector (no LLM)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from pulserca.models import Incident, Signal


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


def _metric_sigma_floor(metric: str) -> float:
    if metric.startswith("null_rate_") or metric == "duplicate_rate":
        return 0.003
    if metric == "job_failure":
        return 0.05
    if metric == "warehouse_cpu_pct":
        return 4.5
    if metric == "query_queue_depth":
        return 1.2
    if metric == "freshness_lag_sec":
        return 8.0
    if "lag" in metric:
        return 12.0
    if metric == "job_duration_sec":
        return 4.0
    if metric == "revenue_usd":
        return 1500.0
    return 15.0


def _hard_sla_check(metric: str, values: np.ndarray) -> tuple[bool, str, float]:
    """Return (breached, rule_name, severity_ratio) if hard SLA violated."""
    recent_tail = values[-15:] if len(values) >= 15 else values
    max_v = float(np.max(recent_tail))
    med_v = float(np.median(recent_tail))
    if metric == "freshness_lag_sec" and max_v > 600.0:
        return True, "SLA:freshness_lag_sec>600", max_v / 600.0
    if metric == "job_failure" and max_v >= 0.5:
        return True, "SLA:job_failure>=1", max_v * 10.0
    if metric.startswith("null_rate_") and med_v > 0.10:
        return True, "SLA:null_rate>0.10", med_v / 0.10
    if metric == "duplicate_rate" and med_v > 0.05:
        return True, "SLA:duplicate_rate>0.05", med_v / 0.05
    return False, "", 0.0


def _severity_from_score(abs_dev: float, sla_breached: bool) -> str:
    if sla_breached and abs_dev >= 8.0:
        return "critical"
    if sla_breached or abs_dev >= 8.0:
        return "high"
    if abs_dev >= 4.0:
        return "medium"
    return "low"


def detect_incident(
    db_path: Path,
    scenario_id: int | None = None,
    lookback_minutes: int = 240,
) -> Incident | None:
    """Detect statistical & SLA anomalies across all metrics and group into one Incident."""
    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute("PRAGMA query_only = ON;")
        max_ts_row = conn.execute("SELECT MAX(ts) FROM metrics_timeseries").fetchone()
        if not max_ts_row or not max_ts_row[0]:
            return None
        end_dt = _parse_iso(str(max_ts_row[0]))
        obs_start_dt = end_dt - timedelta(minutes=lookback_minutes)
        obs_start_iso = _fmt_iso(obs_start_dt)

        df = pd.read_sql_query(
            "SELECT ts, component, metric, value FROM metrics_timeseries ORDER BY component, metric, ts",
            conn,
        )
    finally:
        conn.close()

    if df.empty:
        return None

    df["hour"] = df["ts"].str.slice(11, 13).astype(int)

    signals: list[Signal] = []
    sig_idx = 1

    for (component, metric), grp in df.groupby(["component", "metric"], sort=True):
        grp = grp.sort_values("ts")
        hist = grp[grp["ts"] < obs_start_iso]
        obs = grp[grp["ts"] >= obs_start_iso]
        if hist.empty or obs.empty:
            continue

        # Seasonality-aware per-hour median + MAD baseline
        hourly_med = hist.groupby("hour")["value"].median().to_dict()
        global_med = float(hist["value"].median())
        residuals = np.abs(
            hist["value"].to_numpy(dtype=np.float64)
            - hist["hour"].map(hourly_med).fillna(global_med).to_numpy(dtype=np.float64)
        )
        mad = float(np.median(residuals))
        sigma = max(1.4826 * mad, _metric_sigma_floor(str(metric)))

        obs_vals = obs["value"].to_numpy(dtype=np.float64)
        obs_hours = obs["hour"].to_numpy()
        obs_ts = obs["ts"].tolist()

        expected = np.array([hourly_med.get(int(h), global_med) for h in obs_hours], dtype=np.float64)
        z_series = (obs_vals - expected) / sigma

        # EWMA of z-scores (alpha=0.25) to smooth 1-min spikes and catch sustained shifts
        ewma = np.zeros_like(z_series)
        alpha = 0.25
        for i, z in enumerate(z_series):
            ewma[i] = z if i == 0 else alpha * z + (1.0 - alpha) * ewma[i - 1]

        # Check sustained statistical anomaly in the recent tail (at least 10 points with |ewma| >= 2.3)
        abs_ewma = np.abs(ewma)
        anomalous_mask = abs_ewma >= 2.3
        sla_breached, sla_rule, _ = _hard_sla_check(str(metric), obs_vals)

        # Require anomaly to still be active near the end of the window (last 30 mins)
        active_recent = bool(np.any(anomalous_mask[-30:])) or sla_breached
        sustained_count = int(np.sum(anomalous_mask))

        if not (active_recent and (sustained_count >= 10 or sla_breached)):
            continue

        # Find onset timestamp (first index of the active anomaly block)
        if np.any(anomalous_mask):
            # Walk backwards from the end of anomalous indices to find contiguous run start
            anom_indices = np.where(anomalous_mask)[0]
            onset_i = int(anom_indices[0])
            # Prefer start of the final sustained run if there was an earlier gap > 15 mins
            for k in range(len(anom_indices) - 1, 0, -1):
                if anom_indices[k] - anom_indices[k - 1] > 15:
                    onset_i = int(anom_indices[k])
                    break
        else:
            # Pure SLA breach onset
            sla_idx = np.where(obs_vals > (600.0 if metric == "freshness_lag_sec" else 0.05))[0]
            onset_i = int(sla_idx[0]) if len(sla_idx) else len(obs_vals) - 1

        peak_i = int(np.argmax(abs_ewma))
        peak_dev = float(z_series[peak_i])
        tail_val = float(np.mean(obs_vals[max(onset_i, len(obs_vals) - 30) :]))
        base_val = float(np.mean(expected[max(onset_i, len(obs_vals) - 30) :]))

        methods = ["rolling_median_mad_ewma"]
        if sla_breached:
            methods.append(sla_rule)

        severity = _severity_from_score(abs(peak_dev), sla_breached)
        signals.append(
            Signal(
                signal_id=f"SIG-{sig_idx:03d}",
                metric=str(metric),
                component=str(component),
                start_ts=str(obs_ts[onset_i]),
                peak_ts=str(obs_ts[peak_i]),
                severity=severity,  # type: ignore[arg-type]
                deviation=round(peak_dev, 2),
                baseline=round(base_val, 4),
                current_value=round(tail_val, 4),
                window=f"{obs_start_iso}..{_fmt_iso(end_dt)}",
                detection_method="+".join(methods),
                description=(
                    f"{component}.{metric} deviated ({peak_dev:+.1f}σ): "
                    f"baseline={base_val:.3f}, recent={tail_val:.3f}"
                    + (f" [{sla_rule}]" if sla_breached else "")
                ),
            )
        )
        sig_idx += 1

    if not signals:
        return None

    # Deduplicate & group correlated signals into one Incident
    sev_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    # Sort by severity descending, then |deviation| descending
    signals_sorted = sorted(
        signals,
        key=lambda s: (sev_rank[s.severity], abs(s.deviation)),
        reverse=True,
    )

    earliest_ts = min(s.start_ts for s in signals_sorted)
    top_sig = signals_sorted[0]
    overall_sev = top_sig.severity

    affected_components: list[str] = []
    for s in signals_sorted:
        if s.component not in affected_components:
            affected_components.append(s.component)

    inc_id = (
        f"INC-S{scenario_id}-{end_dt.strftime('%Y%m%d%H%M')}"
        if scenario_id is not None
        else f"INC-{end_dt.strftime('%Y%m%d%H%M')}"
    )

    return Incident(
        incident_id=inc_id,
        scenario_id=scenario_id,
        title=f"Anomaly on {top_sig.component}.{top_sig.metric} ({len(signals_sorted)} correlated signals)",
        start_ts=earliest_ts,
        detected_at=_fmt_iso(end_dt),
        severity=overall_sev,  # type: ignore[arg-type]
        primary_component=top_sig.component,
        primary_metric=top_sig.metric,
        affected_components=affected_components,
        signals=signals_sorted,
    )
