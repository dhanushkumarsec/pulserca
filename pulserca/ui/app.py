"""Professional Streamlit observability & RCA console for PulseRCA."""

from __future__ import annotations

import hashlib
import html
import json
import sqlite3
from pathlib import Path
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from pulserca.agent.orchestrator import PipelineRunResult, run_pulserca
from pulserca.config import AUDIT_LOG_PATH, SCENARIO_NAMES, get_anthropic_api_key, get_scenario_paths


SCENARIO_DESCRIPTIONS: dict[int, str] = {
    1: "Source payload renames customer_id -> cust_id; staging nulls & revenue drop.",
    2: "Transform v2.4.1 deploy introduces join fan-out; duplicates & revenue inflate.",
    3: "Hot-key traffic skews Kafka partition 2 lag; downstream freshness SLA breached.",
    4: "External source API outage drops row volume with zero internal job failures.",
    5: "Ad-hoc BI query storm saturates warehouse CPU & queue across unrelated jobs.",
    6: "Overlapping weak config and lag signals; inconclusive evidence (Low conf).",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_audit_stats(audit_path: Path) -> dict[str, Any]:
    if not audit_path.exists():
        return {"total_calls": 0, "writes_performed": 0, "blocked_calls": 0, "entries": []}
    entries: list[dict[str, Any]] = []
    writes = 0
    blocked = 0
    with audit_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            entries.append(rec)
            writes += int(rec.get("writes_performed", 0))
            if rec.get("status") == "blocked":
                blocked += 1
    return {
        "total_calls": len(entries),
        "writes_performed": writes,
        "blocked_calls": blocked,
        "entries": entries[-100:][::-1],
    }


def _load_metric_window(db_path: Path, component: str, metric: str, hours: int = 12) -> pd.DataFrame:
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute("PRAGMA query_only = ON;")
        df = pd.read_sql_query(
            """
            SELECT ts, value
            FROM metrics_timeseries
            WHERE component = ? AND metric = ?
            ORDER BY ts DESC
            LIMIT ?
            """,
            conn,
            params=(component, metric, hours * 60),
        )
    finally:
        conn.close()
    if df.empty:
        return df
    df = df.sort_values("ts")
    df["dt"] = pd.to_datetime(df["ts"], utc=True)
    return df


def _build_lineage_dot(
    lineage_path: list[str],
    where_comp: str,
    primary_comp: str,
    blast_radius: list[str],
) -> str:
    edges = [
        ("source_api", "orders_raw"),
        ("orders_raw", "ingest_orders"),
        ("ingest_orders", "stg_orders"),
        ("stg_orders", "transform_orders"),
        ("transform_orders", "fct_orders"),
        ("fct_orders", "build_revenue_mart"),
        ("build_revenue_mart", "mart_revenue_daily"),
        ("warehouse", "ingest_orders"),
        ("warehouse", "transform_orders"),
        ("warehouse", "build_revenue_mart"),
        ("warehouse", "sync_inventory"),
        ("inventory_raw", "sync_inventory"),
        ("sync_inventory", "dim_inventory"),
    ]
    path_edges = set(zip(lineage_path, lineage_path[1:]))
    path_nodes = set(lineage_path)
    blast_set = set(blast_radius)

    lines = [
        "digraph G {",
        '  graph [bgcolor="transparent", pad="0.2", ranksep="0.45", nodesep="0.35"];',
        '  rankdir=LR;',
        '  node [shape=box, style="rounded,filled", fontname="Inter,Helvetica,Arial", fontsize=10, margin="0.14,0.08"];',
        '  edge [arrowsize=0.7];',
    ]
    all_nodes = {u for u, _ in edges} | {v for _, v in edges}
    for n in sorted(all_nodes):
        if n == where_comp:
            lines.append(
                f'  "{n}" [fillcolor="#450A0A", color="#EF4444", fontcolor="#FECACA", penwidth=1.8, label="{n}\\n[ROOT CAUSE]"];'
            )
        elif n == primary_comp:
            lines.append(
                f'  "{n}" [fillcolor="#431407", color="#F97316", fontcolor="#FED7AA", penwidth=1.5, label="{n}\\n[SYMPTOM]"];'
            )
        elif n in path_nodes or n in blast_set:
            lines.append(
                f'  "{n}" [fillcolor="#422006", color="#EAB308", fontcolor="#FEF08A", penwidth=1.2];'
            )
        else:
            lines.append(
                f'  "{n}" [fillcolor="#1E293B", color="#475569", fontcolor="#CBD5E1", penwidth=1.0];'
            )

    for u, v in edges:
        if (u, v) in path_edges:
            lines.append(f'  "{u}" -> "{v}" [color="#EF4444", penwidth=1.8];')
        elif u in path_nodes and v in blast_set:
            lines.append(f'  "{u}" -> "{v}" [color="#F97316", penwidth=1.2, style="dashed"];')
        else:
            lines.append(f'  "{u}" -> "{v}" [color="#334155", penwidth=1.0];')
    lines.append("}")
    return "\n".join(lines)


def _inject_styles() -> None:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');

        :root {
            --bg-canvas: #0B111E;
            --bg-card: #111827;
            --bg-elevated: #182234;
            --border-subtle: #1F2937;
            --border-strong: #334155;
            --text-primary: #F1F5F9;
            --text-secondary: #CBD5E1;
            --text-muted: #94A3B8;
            --accent-blue: #3B82F6;
            --accent-red: #EF4444;
            --accent-amber: #F59E0B;
            --accent-green: #10B981;
        }

        html, body, [class*="css"] {
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            color: var(--text-primary);
        }

        .stApp {
            background-color: var(--bg-canvas);
        }

        #MainMenu {visibility: hidden;}
        footer {visibility: hidden;}
        [data-testid="stDecoration"] {display: none;}

        .block-container {
            padding-top: 1.5rem;
            padding-bottom: 2.5rem;
            max-width: 1360px;
        }

        [data-testid="stSidebar"] {
            background-color: #0F172A;
            border-right: 1px solid var(--border-subtle);
        }
        [data-testid="stSidebar"] .block-container {
            padding-top: 1.5rem;
        }

        .sidebar-section-label {
            font-size: 11px;
            font-weight: 600;
            letter-spacing: 0.06em;
            text-transform: uppercase;
            color: var(--text-muted);
            margin-top: 1rem;
            margin-bottom: 0.4rem;
        }

        .sidebar-card {
            background: var(--bg-elevated);
            border: 1px solid var(--border-subtle);
            border-radius: 6px;
            padding: 10px 12px;
            font-size: 12px;
            color: var(--text-secondary);
            line-height: 1.6;
        }
        .sidebar-card code {
            background: #0B111E;
            color: #93C5FD;
            padding: 1px 5px;
            border-radius: 3px;
        }

        /* Top header bar */
        .header-bar {
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 12px;
            background: var(--bg-card);
            border: 1px solid var(--border-subtle);
            border-radius: 8px;
            padding: 14px 20px;
            margin-bottom: 14px;
        }
        .header-left {
            display: flex;
            align-items: baseline;
            gap: 12px;
            flex-wrap: wrap;
        }
        .brand-name {
            font-size: 18px;
            font-weight: 700;
            letter-spacing: -0.02em;
            color: var(--text-primary);
        }
        .incident-id-chip {
            font-family: 'JetBrains Mono', monospace;
            font-size: 12px;
            font-weight: 500;
            color: var(--text-secondary);
            background: var(--bg-elevated);
            border: 1px solid var(--border-strong);
            padding: 2px 8px;
            border-radius: 4px;
        }
        .scenario-subtitle {
            font-size: 13px;
            color: var(--text-muted);
        }
        .header-pills {
            display: flex;
            align-items: center;
            gap: 8px;
            flex-wrap: wrap;
        }
        .pill {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-family: 'JetBrains Mono', monospace;
            font-size: 11px;
            font-weight: 500;
            padding: 4px 10px;
            border-radius: 999px;
            border: 1px solid;
        }
        .pill-readonly {
            background: rgba(16, 185, 129, 0.12);
            color: #34D399;
            border-color: rgba(16, 185, 129, 0.35);
        }
        .pill-neutral {
            background: var(--bg-elevated);
            color: var(--text-secondary);
            border-color: var(--border-strong);
        }
        .dot-green {
            width: 6px;
            height: 6px;
            border-radius: 50%;
            background: #10B981;
            display: inline-block;
        }

        /* KPI Strip */
        .kpi-grid {
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 12px;
            margin-bottom: 16px;
        }
        @media (max-width: 900px) {
            .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        }
        .kpi-card {
            background: var(--bg-card);
            border: 1px solid var(--border-subtle);
            border-radius: 8px;
            padding: 14px 16px;
        }
        .kpi-label {
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--text-muted);
            margin-bottom: 6px;
        }
        .kpi-value {
            font-size: 18px;
            font-weight: 600;
            color: var(--text-primary);
            font-variant-numeric: tabular-nums;
            line-height: 1.2;
        }
        .kpi-mono {
            font-family: 'JetBrains Mono', monospace;
            font-size: 15px;
        }
        .kpi-sub {
            font-size: 12px;
            color: var(--text-muted);
            margin-top: 4px;
        }
        .conf-bar-track {
            width: 100%;
            height: 5px;
            background: #1E293B;
            border-radius: 999px;
            overflow: hidden;
            margin-top: 8px;
        }
        .conf-bar-fill {
            height: 100%;
            border-radius: 999px;
        }

        /* Section Panels */
        .panel {
            background: var(--bg-card);
            border: 1px solid var(--border-subtle);
            border-radius: 8px;
            padding: 18px 20px;
            margin-bottom: 14px;
        }
        .panel-title {
            font-size: 12px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--text-muted);
            margin-bottom: 12px;
            padding-bottom: 8px;
            border-bottom: 1px solid var(--border-subtle);
        }
        .field-row {
            margin-bottom: 12px;
        }
        .field-label {
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: var(--text-muted);
            margin-bottom: 3px;
        }
        .field-body {
            font-size: 14px;
            line-height: 1.55;
            color: var(--text-primary);
        }

        /* Lineage breadcrumbs */
        .lineage-strip {
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 6px;
            margin-top: 4px;
        }
        .node-chip {
            font-family: 'JetBrains Mono', monospace;
            font-size: 12px;
            padding: 3px 9px;
            border-radius: 4px;
            background: var(--bg-elevated);
            border: 1px solid var(--border-strong);
            color: var(--text-secondary);
        }
        .node-chip-root {
            background: rgba(239, 68, 68, 0.14);
            border-color: rgba(239, 68, 68, 0.5);
            color: #FCA5A5;
            font-weight: 600;
        }
        .node-chip-symptom {
            background: rgba(249, 115, 22, 0.14);
            border-color: rgba(249, 115, 22, 0.5);
            color: #FDBA74;
            font-weight: 600;
        }
        .arrow-sep {
            color: var(--text-muted);
            font-size: 12px;
        }

        /* Hypothesis cards */
        .hyp-card {
            background: var(--bg-elevated);
            border: 1px solid var(--border-subtle);
            border-left: 3px solid #475569;
            border-radius: 6px;
            padding: 12px 16px;
            margin-bottom: 10px;
        }
        .hyp-supported { border-left-color: #10B981; }
        .hyp-open { border-left-color: #F59E0B; }
        .hyp-refuted { border-left-color: #475569; opacity: 0.78; }
        .hyp-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
            margin-bottom: 6px;
        }
        .hyp-title {
            font-size: 13.5px;
            font-weight: 600;
            color: var(--text-primary);
        }
        .status-tag {
            font-family: 'JetBrains Mono', monospace;
            font-size: 10.5px;
            font-weight: 600;
            padding: 2px 8px;
            border-radius: 4px;
            text-transform: uppercase;
        }
        .tag-supported { background: rgba(16, 185, 129, 0.14); color: #34D399; border: 1px solid rgba(16, 185, 129, 0.35); }
        .tag-open { background: rgba(245, 158, 11, 0.14); color: #FBBF24; border: 1px solid rgba(245, 158, 11, 0.35); }
        .tag-refuted { background: #1E293B; color: #94A3B8; border: 1px solid #334155; }
        .hyp-meta {
            font-size: 12px;
            color: var(--text-secondary);
            line-height: 1.5;
        }
        .eid-pill {
            font-family: 'JetBrains Mono', monospace;
            font-size: 11px;
            background: rgba(59, 130, 246, 0.14);
            color: #93C5FD;
            border: 1px solid rgba(59, 130, 246, 0.35);
            padding: 1px 6px;
            border-radius: 3px;
            margin-right: 4px;
        }
        .eid-pill-against {
            background: rgba(239, 68, 68, 0.14);
            color: #FCA5A5;
            border-color: rgba(239, 68, 68, 0.35);
        }

        /* Clean Tabs */
        .stTabs [data-baseweb="tab-list"] {
            gap: 24px;
            border-bottom: 1px solid var(--border-subtle);
            background: transparent;
            margin-bottom: 16px;
        }
        .stTabs [data-baseweb="tab"] {
            font-size: 13.5px;
            font-weight: 500;
            color: var(--text-muted);
            padding: 8px 2px;
            background: transparent;
        }
        .stTabs [aria-selected="true"] {
            color: var(--text-primary) !important;
            font-weight: 600 !important;
        }

        /* Action items */
        .action-item {
            padding: 9px 12px;
            border-left: 2px solid #3B82F6;
            background: var(--bg-elevated);
            margin-bottom: 6px;
            font-size: 13px;
            color: var(--text-primary);
            border-radius: 0 4px 4px 0;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _conf_color(label: str) -> str:
    return {"High": "#10B981", "Medium": "#F59E0B", "Low": "#EF4444"}.get(label, "#94A3B8")


def _render_metric_chart(df: pd.DataFrame, component: str, metric: str, onset_ts: str, baseline_val: float) -> None:
    if df.empty:
        st.caption("No telemetry points available for this metric.")
        return

    onset_dt = pd.to_datetime(onset_ts, utc=True)
    max_dt = df["dt"].max()
    df_plot = df.copy()
    df_plot["phase"] = df_plot["dt"].apply(lambda d: "Incident" if d >= onset_dt else "Baseline")

    y_min = float(df_plot["value"].min())
    y_max = float(df_plot["value"].max())
    pad = max((y_max - y_min) * 0.1, 1e-4)

    band_df = pd.DataFrame([{"start": onset_dt, "end": max_dt, "y1": y_min - pad, "y2": y_max + pad}])
    rule_df = pd.DataFrame([{"baseline": baseline_val}])

    band = (
        alt.Chart(band_df)
        .mark_rect(color="#7F1D1D", opacity=0.28)
        .encode(x="start:T", x2="end:T", y=alt.Y("y1:Q"), y2=alt.Y2("y2:Q"))
    )
    onset_rule = (
        alt.Chart(pd.DataFrame([{"onset": onset_dt}]))
        .mark_rule(color="#EF4444", strokeDash=[4, 3], strokeWidth=1.4)
        .encode(x="onset:T")
    )
    base_rule = (
        alt.Chart(rule_df)
        .mark_rule(color="#64748B", strokeDash=[3, 3], strokeWidth=1.1)
        .encode(y="baseline:Q")
    )
    line = (
        alt.Chart(df_plot)
        .mark_line(strokeWidth=2.0)
        .encode(
            x=alt.X("dt:T", title=None, axis=alt.Axis(format="%H:%M", labelColor="#94A3B8", gridColor="#1F2937", domainColor="#334155")),
            y=alt.Y(
                "value:Q",
                title=f"{component}.{metric}",
                scale=alt.Scale(domain=[y_min - pad, y_max + pad]),
                axis=alt.Axis(labelColor="#94A3B8", titleColor="#CBD5E1", gridColor="#1F2937", domainColor="#334155"),
            ),
            color=alt.Color(
                "phase:N",
                scale=alt.Scale(domain=["Baseline", "Incident"], range=["#60A5FA", "#F87171"]),
                legend=alt.Legend(title=None, orient="top-right", labelColor="#CBD5E1"),
            ),
            tooltip=[
                alt.Tooltip("ts:N", title="Timestamp (UTC)"),
                alt.Tooltip("value:Q", title="Value", format=",.4f"),
                alt.Tooltip("phase:N", title="Window"),
            ],
        )
    )

    chart = (
        (band + base_rule + line + onset_rule)
        .properties(height=300, background="transparent")
        .configure_view(strokeWidth=0, fill="transparent")
    )
    st.altair_chart(chart, use_container_width=True)


def main() -> None:
    st.set_page_config(page_title="PulseRCA Console", layout="wide", initial_sidebar_state="expanded")
    _inject_styles()

    audit_stats = _read_audit_stats(AUDIT_LOG_PATH)

    with st.sidebar:
        st.markdown('<div style="font-size:15px;font-weight:700;color:#F1F5F9;">PulseRCA</div>', unsafe_allow_html=True)
        st.markdown('<div style="font-size:12px;color:#94A3B8;margin-bottom:8px;">Incident Diagnosis Console</div>', unsafe_allow_html=True)

        st.markdown('<div class="sidebar-section-label">Incident Scenario</div>', unsafe_allow_html=True)
        scenario_options = {f"S{sid} — {name}": sid for sid, name in SCENARIO_NAMES.items()}
        selected_label = st.selectbox("Scenario", list(scenario_options.keys()), label_visibility="collapsed")
        scenario_id = scenario_options[selected_label]
        st.caption(SCENARIO_DESCRIPTIONS[scenario_id])

        st.markdown('<div class="sidebar-section-label">Execution Mode</div>', unsafe_allow_html=True)
        has_key = bool(get_anthropic_api_key())
        force_offline = st.checkbox(
            "Deterministic offline mode",
            value=not has_key,
            disabled=not has_key,
            help="Automatically enabled when ANTHROPIC_API_KEY is unset.",
        )
        run_btn = st.button("Run Analysis", type="primary", use_container_width=True)

        st.markdown('<div class="sidebar-section-label">Read-Only Controls</div>', unsafe_allow_html=True)
        st.markdown(
            f"""
            <div class="sidebar-card">
                <div><strong>SQLite URI:</strong> <code>?mode=ro</code></div>
                <div><strong>Session PRAGMA:</strong> <code>query_only=ON</code></div>
                <div><strong>SQL AST Gate:</strong> <code>sqlglot</code> single-SELECT</div>
                <div><strong>Tool Allowlist:</strong> 8 read-only tools</div>
                <div style="margin-top:6px;padding-top:6px;border-top:1px solid #334155;">
                    Audited calls: <strong>{audit_stats['total_calls']}</strong> ·
                    Blocked: <strong>{audit_stats['blocked_calls']}</strong> ·
                    Writes: <strong>{audit_stats['writes_performed']}</strong>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    if "last_result" not in st.session_state or run_btn or st.session_state.get("last_scenario_id") != scenario_id:
        paths = get_scenario_paths(scenario_id)
        if not paths.db_path.exists():
            st.error(f"Database missing at {paths.db_path}. Run `python scripts/generate_platform.py` first.")
            return
        before_hash = _sha256(paths.db_path)
        with st.spinner(f"Investigating Scenario {scenario_id}..."):
            res: PipelineRunResult = run_pulserca(scenario_id=scenario_id, force_offline=force_offline)
        after_hash = _sha256(paths.db_path)
        st.session_state["last_result"] = res
        st.session_state["last_scenario_id"] = scenario_id
        st.session_state["hash_ok"] = before_hash == after_hash
        st.session_state["db_hash"] = after_hash[:12]
        audit_stats = _read_audit_stats(AUDIT_LOG_PATH)

    res: PipelineRunResult = st.session_state["last_result"]
    inc = res.incident
    inv = res.investigation
    diag = res.diagnosis
    db_hash_short = st.session_state.get("db_hash", "verified")
    hash_ok = st.session_state.get("hash_ok", True)

    # Top Header Bar
    scenario_title = html.escape(SCENARIO_NAMES.get(scenario_id, "Incident"))
    st.markdown(
        f"""
        <div class="header-bar">
            <div class="header-left">
                <span class="brand-name">PulseRCA</span>
                <span class="incident-id-chip">{html.escape(diag.incident_id)}</span>
                <span class="scenario-subtitle">Scenario {scenario_id}: {scenario_title}</span>
            </div>
            <div class="header-pills">
                <span class="pill pill-readonly"><span class="dot-green"></span>READ-ONLY: {audit_stats['writes_performed']} writes performed</span>
                <span class="pill pill-neutral">SHA-256 {html.escape(db_hash_short)} ({'INTACT' if hash_ok else 'CHANGED'})</span>
                <span class="pill pill-neutral">{html.escape(diag.mode.upper())} · {diag.total_tool_calls} calls</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 4-Column KPI Summary Strip
    conf_color = _conf_color(diag.confidence_label)
    conf_pct = int(round(diag.confidence * 100))
    st.markdown(
        f"""
        <div class="kpi-grid">
            <div class="kpi-card">
                <div class="kpi-label">Root Cause Category</div>
                <div class="kpi-value kpi-mono">{html.escape(diag.category)}</div>
                <div class="kpi-sub">Severity: {html.escape(inc.severity.upper())} · {len(inc.signals)} signals</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">Attributed Component</div>
                <div class="kpi-value kpi-mono">{html.escape(diag.where_component)}</div>
                <div class="kpi-sub">Blast radius: {len(diag.blast_radius)} downstream assets</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">Calibrated Confidence</div>
                <div class="kpi-value" style="color:{conf_color};">{diag.confidence:.2f} · {html.escape(diag.confidence_label)}</div>
                <div class="conf-bar-track"><div class="conf-bar-fill" style="width:{conf_pct}%;background:{conf_color};"></div></div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">Estimated Onset (UTC)</div>
                <div class="kpi-value kpi-mono">{html.escape(diag.estimated_onset_ts)}</div>
                <div class="kpi-sub">Detected at {html.escape(inc.detected_at)}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    tab_diag, tab_detect, tab_invest, tab_audit = st.tabs(
        ["Diagnosis & Lineage", "Detection Telemetry", "Investigation & Hypotheses", "Audit Trail"]
    )

    # ------------------------------------------------------------------
    # Tab 1: Diagnosis & Lineage
    # ------------------------------------------------------------------
    with tab_diag:
        col_left, col_right = st.columns([1.35, 1.0], gap="medium")

        with col_left:
            # Build lineage breadcrumb HTML
            chips = []
            for idx, node in enumerate(diag.lineage_path):
                cls = "node-chip"
                if node == diag.where_component:
                    cls += " node-chip-root"
                elif node == inc.primary_component:
                    cls += " node-chip-symptom"
                chips.append(f'<span class="{cls}">{html.escape(node)}</span>')
                if idx < len(diag.lineage_path) - 1:
                    chips.append('<span class="arrow-sep">-&gt;</span>')
            lineage_html = "".join(chips)
            blast_html = "".join(f'<span class="node-chip">{html.escape(b)}</span>' for b in diag.blast_radius) or '<span class="kpi-sub">Isolated</span>'

            st.markdown(
                f"""
                <div class="panel">
                    <div class="panel-title">Executive Diagnosis</div>
                    <div class="field-row">
                        <div class="field-label">Summary</div>
                        <div class="field-body">{html.escape(diag.summary)}</div>
                    </div>
                    <div class="field-row">
                        <div class="field-label">Root Cause (What)</div>
                        <div class="field-body">{html.escape(diag.root_cause)}</div>
                    </div>
                    <div class="field-row">
                        <div class="field-label">Causal Explanation (Why)</div>
                        <div class="field-body">{html.escape(diag.why)}</div>
                    </div>
                    <div class="field-row">
                        <div class="field-label">Propagation Path (Where)</div>
                        <div class="lineage-strip">{lineage_html}</div>
                    </div>
                    <div class="field-row" style="margin-bottom:0;">
                        <div class="field-label">Downstream Blast Radius</div>
                        <div class="lineage-strip">{blast_html}</div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if diag.causal_chain:
                st.markdown('<div class="panel"><div class="panel-title">Causal Timeline</div>', unsafe_allow_html=True)
                chain_df = pd.DataFrame(
                    [
                        {
                            "Timestamp (UTC)": c.ts,
                            "Component": c.component,
                            "Event": c.event,
                            "Evidence": c.evidence_id,
                        }
                        for c in diag.causal_chain
                    ]
                )
                st.dataframe(chain_df, use_container_width=True, hide_index=True)
                st.markdown("</div>", unsafe_allow_html=True)

            st.markdown('<div class="panel"><div class="panel-title">Advisory Recommended Actions (Read-Only — Not Executed)</div>', unsafe_allow_html=True)
            for act in diag.recommended_actions:
                st.markdown(f'<div class="action-item">{html.escape(act)}</div>', unsafe_allow_html=True)
            if diag.unknowns:
                st.markdown('<div class="field-label" style="margin-top:12px;">Open Unknowns</div>', unsafe_allow_html=True)
                for u in diag.unknowns:
                    st.caption(f"• {u}")
            st.markdown("</div>", unsafe_allow_html=True)

        with col_right:
            st.markdown('<div class="panel"><div class="panel-title">Lineage Propagation Graph</div>', unsafe_allow_html=True)
            dot = _build_lineage_dot(diag.lineage_path, diag.where_component, inc.primary_component, diag.blast_radius)
            st.graphviz_chart(dot, use_container_width=True)
            st.caption("Red: root cause | Amber: symptom | Yellow: propagation path | Slate: unaffected sibling assets")
            st.markdown("</div>", unsafe_allow_html=True)

            bd = diag.rubric_breakdown
            rubric_rows = [
                {"Factor": "Corroborating Modalities", "Score": f"+{bd.independent_sources_score:.2f}"},
                {"Factor": "Temporal Alignment", "Score": f"+{bd.temporal_alignment_score:.2f}"},
                {"Factor": "Alternatives Refuted", "Score": f"+{bd.alternatives_refuted_score:.2f}"},
                {"Factor": "Mechanism Explained", "Score": f"+{bd.mechanism_explained_score:.2f}"},
                {"Factor": "Contradiction Penalty", "Score": f"-{bd.contradiction_penalty:.2f}"},
                {"Factor": "Single-Source Penalty", "Score": f"-{bd.single_source_penalty:.2f}"},
                {"Factor": "Competing Unrefuted Penalty", "Score": f"-{bd.competing_hypotheses_penalty:.2f}"},
                {"Factor": "Final Calibrated Score", "Score": f"{bd.final_confidence:.2f} ({diag.confidence_label})"},
            ]
            st.markdown('<div class="panel"><div class="panel-title">Confidence Rubric Breakdown</div>', unsafe_allow_html=True)
            st.dataframe(pd.DataFrame(rubric_rows), use_container_width=True, hide_index=True)
            st.caption(diag.confidence_rationale)
            st.markdown("</div>", unsafe_allow_html=True)

    # ------------------------------------------------------------------
    # Tab 2: Stage A Detection Telemetry
    # ------------------------------------------------------------------
    with tab_detect:
        sig_labels = [f"{s.signal_id} · {s.component}.{s.metric} ({s.deviation:+.1f}σ)" for s in inc.signals]
        chosen_idx = st.selectbox("Select detected signal to inspect", range(len(sig_labels)), format_func=lambda i: sig_labels[i])
        chosen_sig = inc.signals[chosen_idx]

        paths = get_scenario_paths(diag.scenario_id)
        df_chart = _load_metric_window(paths.db_path, chosen_sig.component, chosen_sig.metric, hours=12)

        st.markdown('<div class="panel"><div class="panel-title">12-Hour Metric Telemetry vs Seasonality Baseline</div>', unsafe_allow_html=True)
        _render_metric_chart(df_chart, chosen_sig.component, chosen_sig.metric, chosen_sig.start_ts, chosen_sig.baseline)
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown('<div class="panel"><div class="panel-title">Correlated Stage A Signals</div>', unsafe_allow_html=True)
        sig_df = pd.DataFrame([s.model_dump() for s in inc.signals])[
            ["signal_id", "component", "metric", "start_ts", "severity", "deviation", "baseline", "current_value", "detection_method"]
        ]
        st.dataframe(sig_df, use_container_width=True, hide_index=True)
        st.markdown("</div>", unsafe_allow_html=True)

    # ------------------------------------------------------------------
    # Tab 3: Stage B Investigation & Hypothesis Board
    # ------------------------------------------------------------------
    with tab_invest:
        col_h, col_t = st.columns([1.05, 1.15], gap="medium")

        with col_h:
            st.markdown('<div class="panel"><div class="panel-title">Structured Hypothesis Board</div>', unsafe_allow_html=True)
            for h in inv.hypotheses:
                card_cls = f"hyp-card hyp-{h.status}"
                tag_cls = f"status-tag tag-{h.status}"
                for_pills = "".join(f'<span class="eid-pill">{html.escape(e)}</span>' for e in h.evidence_for) or "None"
                against_pills = "".join(f'<span class="eid-pill eid-pill-against">{html.escape(e)}</span>' for e in h.evidence_against) or "None"
                st.markdown(
                    f"""
                    <div class="{card_cls}">
                        <div class="hyp-header">
                            <span class="hyp-title">{html.escape(h.id)} · {html.escape(h.category)} ({html.escape(h.target_component)})</span>
                            <span class="{tag_cls}">{html.escape(h.status)}</span>
                        </div>
                        <div class="hyp-meta" style="margin-bottom:6px;">{html.escape(h.statement)}</div>
                        <div class="hyp-meta"><strong>For:</strong> {for_pills} &nbsp; <strong>Against:</strong> {against_pills}</div>
                        <div class="hyp-meta" style="color:#94A3B8;margin-top:4px;">{html.escape(h.confidence_notes)}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            st.markdown("</div>", unsafe_allow_html=True)

        with col_t:
            st.markdown(f'<div class="panel"><div class="panel-title">Read-Only Tool Trace ({inv.total_tool_calls} calls)</div>', unsafe_allow_html=True)
            trace_df = pd.DataFrame(
                [
                    {
                        "Step": t.step,
                        "ID": t.evidence_id,
                        "Tool": t.tool,
                        "ms": t.duration_ms,
                        "Finding": t.summary,
                    }
                    for t in inv.trace
                ]
            )
            st.dataframe(trace_df, use_container_width=True, hide_index=True, height=340)

            ev_options = [f"{e.evidence_id} · {e.tool} ({e.source})" for e in inv.evidence]
            sel_ev_idx = st.selectbox("Inspect evidence payload", range(len(ev_options)), format_func=lambda i: ev_options[i])
            sel_ev = inv.evidence[sel_ev_idx]
            st.caption(f"SHA-256 hash: `{sel_ev.result_hash}` · Duration: `{sel_ev.duration_ms} ms`")
            st.json(sel_ev.data)
            st.markdown("</div>", unsafe_allow_html=True)

    # ------------------------------------------------------------------
    # Tab 4: Audit Trail
    # ------------------------------------------------------------------
    with tab_audit:
        st.markdown('<div class="panel"><div class="panel-title">Append-Only Read-Only Audit Log (audit/audit.jsonl)</div>', unsafe_allow_html=True)
        if audit_stats["entries"]:
            audit_df = pd.DataFrame(audit_stats["entries"])
            cols = [c for c in ["timestamp", "evidence_id", "tool", "status", "duration_ms", "result_hash", "writes_performed"] if c in audit_df.columns]
            st.dataframe(audit_df[cols], use_container_width=True, hide_index=True)
        else:
            st.caption("No audit records found yet.")
        st.markdown("</div>", unsafe_allow_html=True)


if __name__ == "__main__":
    main()
