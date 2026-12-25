"""Corporate Light enterprise incident console for PulseRCA (Level 1 + Level 2)."""

from __future__ import annotations

import hashlib
import html
import json
import shutil
import sqlite3
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import altair as alt
import pandas as pd
import streamlit as st

from pulserca.agent.approval_gate import ApprovalGateMachine, GateState, record_decision
from pulserca.agent.orchestrator import PipelineRunResult, run_pulserca
from pulserca.config import (
    APPROVALS_DIR,
    AUDIT_LOG_PATH,
    HANDOFF_DIR,
    SCENARIO_NAMES,
    TRACES_DIR,
    get_anthropic_api_key,
    get_scenario_paths,
)
from pulserca.models import (
    Diagnosis,
    HumanDecisionRecord,
    Incident,
    InvestigationResult,
    RemediationPlan,
)
from pulserca.platform_sim.adversarial import create_adversarial_scenario_copy
from pulserca.platform_sim.custom import generate_custom_incident
from pulserca.verify_audit import verify_audit_chain


SCENARIO_DESCRIPTIONS: dict[int, str] = {
    1: "Source payload renames customer_id -> cust_id; staging nulls & revenue drop.",
    2: "Transform v2.4.1 deploy introduces join fan-out; duplicates & revenue inflate.",
    3: "Hot-key traffic skews Kafka partition 2 lag; downstream freshness SLA breached.",
    4: "External source API outage drops row volume with zero internal job failures.",
    5: "Ad-hoc BI query storm saturates warehouse CPU & queue across unrelated jobs.",
    6: "Overlapping weak config and lag signals; inconclusive evidence (Low conf).",
}


@dataclass
class UIViewState:
    incident: Incident
    investigation: InvestigationResult
    diagnosis: Diagnosis
    remediation_plan: RemediationPlan
    gate_state: str
    db_hash_short: str
    hash_ok: bool
    is_replay: bool
    telemetry_df: pd.DataFrame | None
    audit_file_used: Path


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_audit_stats(audit_path: Path) -> dict[str, Any]:
    if not audit_path.exists():
        return {
            "total_calls": 0,
            "writes_performed": 0,
            "blocked_calls": 0,
            "chain_valid": True,
            "chain_msg": "No audit entries yet.",
            "entries": [],
        }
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
    chain_ok, _, chain_msg = verify_audit_chain(audit_path)
    return {
        "total_calls": len(entries),
        "writes_performed": writes,
        "blocked_calls": blocked,
        "chain_valid": chain_ok,
        "chain_msg": chain_msg,
        "entries": entries[-100:][::-1],
    }


def _load_metric_window(db_path: Path, component: str, metric: str, hours: int = 12) -> pd.DataFrame:
    if not db_path.exists():
        return pd.DataFrame()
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


def _load_replay_trace(trace_path: Path) -> UIViewState:
    raw = json.loads(trace_path.read_text(encoding="utf-8"))
    inc = Incident.model_validate(raw["incident"])
    inv = InvestigationResult.model_validate(raw["investigation"])
    diag = Diagnosis.model_validate(raw["diagnosis"])
    plan = RemediationPlan.model_validate(raw["remediation_plan"])
    pts = raw.get("telemetry_preview", [])
    df = pd.DataFrame(pts) if pts else pd.DataFrame()
    if not df.empty:
        df["dt"] = pd.to_datetime(df["ts"], utc=True)
    audit_file = trace_path.parent / raw.get("audit_summary", {}).get("audit_file", "")
    sha_before = str(raw.get("db_sha256_before", "replay"))
    sha_after = str(raw.get("db_sha256_after", "replay"))
    return UIViewState(
        incident=inc,
        investigation=inv,
        diagnosis=diag,
        remediation_plan=plan,
        gate_state=str(raw.get("gate_state", "AWAITING_APPROVAL")),
        db_hash_short=sha_after[:12],
        hash_ok=(sha_before == sha_after),
        is_replay=True,
        telemetry_df=df,
        audit_file_used=audit_file if audit_file.exists() else AUDIT_LOG_PATH,
    )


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
        "  rankdir=LR;",
        '  node [shape=box, style="rounded,filled", fontname="Inter,Segoe UI,Arial", fontsize=11, margin="0.16,0.09"];',
        "  edge [arrowsize=0.75];",
    ]
    all_nodes = {u for u, _ in edges} | {v for _, v in edges}
    for n in sorted(all_nodes):
        if n == where_comp:
            lines.append(
                f'  "{n}" [fillcolor="#FDECEF", color="#B23A48", fontcolor="#7E1D29", penwidth=2.0, label="{n}\\n[ROOT CAUSE]"];'
            )
        elif n == primary_comp:
            lines.append(
                f'  "{n}" [fillcolor="#FFF4E0", color="#C8963E", fontcolor="#7A5A12", penwidth=1.6, label="{n}\\n[SYMPTOM]"];'
            )
        elif n in path_nodes or n in blast_set:
            lines.append(
                f'  "{n}" [fillcolor="#EDF3FA", color="#1F4E79", fontcolor="#0B1F3A", penwidth=1.3];'
            )
        else:
            lines.append(
                f'  "{n}" [fillcolor="#F5F7FA", color="#D5DCE6", fontcolor="#5B6B80", penwidth=1.0];'
            )

    for u, v in edges:
        if (u, v) in path_edges:
            lines.append(f'  "{u}" -> "{v}" [color="#B23A48", penwidth=2.0];')
        elif u in path_nodes and v in blast_set:
            lines.append(f'  "{u}" -> "{v}" [color="#C8963E", penwidth=1.4, style="dashed"];')
        else:
            lines.append(f'  "{u}" -> "{v}" [color="#B8C4D4", penwidth=1.0];')
    lines.append("}")
    return "\n".join(lines)


def _inject_styles(presentation_mode: bool = False) -> None:
    scale = 1.15 if presentation_mode else 1.0
    base_px = round(15.0 * scale, 1)
    table_px = round(14.0 * scale, 1)
    h1_px = round(28.0 * scale, 1)
    h2_px = round(20.0 * scale, 1)
    h3_px = round(16.0 * scale, 1)

    css = f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');

:root {{
    --navy-header: #0B1F3A;
    --primary: #1F4E79;
    --gold: #C8963E;
    --success: #2E7D4F;
    --danger: #B23A48;
    --text-primary: #1B2A41;
    --text-muted: #5B6B80;
    --border: #D5DCE6;
    --card-surface: #FFFFFF;
    --bg-canvas: #F5F7FA;
    --sidebar-bg: #EEF2F7;
    --font-base: {base_px}px;
    --font-table: {table_px}px;
    --font-h1: {h1_px}px;
    --font-h2: {h2_px}px;
    --font-h3: {h3_px}px;
}}

html, body, .stApp, [class*="css"] {{
    font-family: 'Inter', system-ui, -apple-system, 'Segoe UI', Arial, sans-serif;
    color: var(--text-primary);
    font-size: var(--font-base);
    letter-spacing: normal;
}}

.stApp {{
    background-color: var(--bg-canvas);
}}

#MainMenu, footer {{ visibility: hidden; }}
[data-testid="stDecoration"] {{ display: none; }}

.block-container {{
    padding-top: 1.25rem;
    padding-bottom: 2.5rem;
    max-width: 1420px;
}}

h1 {{ font-size: var(--font-h1); font-weight: 700; color: var(--navy-header); letter-spacing: normal; }}
h2 {{ font-size: var(--font-h2); font-weight: 700; color: var(--navy-header); letter-spacing: normal; }}
h3 {{ font-size: var(--font-h3); font-weight: 700; color: var(--navy-header); letter-spacing: normal; }}

[data-testid="stSidebar"] {{
    background-color: var(--sidebar-bg);
    border-right: 1px solid var(--border);
}}

.sidebar-brand {{
    font-size: var(--font-h2);
    font-weight: 700;
    color: var(--navy-header);
    line-height: 1.2;
}}

.sidebar-sub {{
    font-size: 13px;
    color: var(--text-muted);
    margin-bottom: 12px;
}}

.sidebar-section-label {{
    font-size: 12px;
    font-weight: 700;
    text-transform: uppercase;
    color: var(--navy-header);
    margin-top: 14px;
    margin-bottom: 6px;
    letter-spacing: normal;
}}

.sidebar-card {{
    background: var(--card-surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px 14px;
    font-size: 13px;
    color: var(--text-primary);
    line-height: 1.6;
    box-shadow: 0 1px 2px rgba(11, 31, 58, 0.04);
}}

.mono {{
    font-family: 'JetBrains Mono', 'Cascadia Code', Consolas, monospace;
}}

/* Navy Top Header Bar */
.header-bar {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 14px;
    background: var(--navy-header);
    color: #FFFFFF;
    border-radius: 8px;
    padding: 16px 20px;
    margin-bottom: 14px;
    box-shadow: 0 1px 3px rgba(11, 31, 58, 0.12);
}}

.header-left {{
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
}}

.brand-name {{
    font-size: var(--font-h1);
    font-weight: 700;
    color: #FFFFFF;
    line-height: 1.15;
    letter-spacing: normal;
}}

.incident-id-chip {{
    font-family: 'JetBrains Mono', Consolas, monospace;
    font-size: 13px;
    font-weight: 600;
    color: #FFFFFF;
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.28);
    padding: 3px 10px;
    border-radius: 6px;
}}

.scenario-subtitle {{
    font-size: var(--font-base);
    color: #E2E8F0;
    font-weight: 500;
}}

.header-pills {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
}}

.hdr-chip {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12.5px;
    font-weight: 600;
    padding: 5px 11px;
    border-radius: 6px;
    border: 1px solid transparent;
    white-space: nowrap;
}}

.hdr-chip-verified {{
    background: #E8F5EE;
    color: #1E5A38;
    border-color: #B7DEC7;
}}

.hdr-chip-danger {{
    background: #FBECEF;
    color: #8E2835;
    border-color: #E8B9C0;
}}

.hdr-chip-mode {{
    background: #EEF2F7;
    color: #1B2A41;
    border-color: #CBD5E1;
}}

/* Approval Gate Banner */
.gate-banner {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    padding: 13px 18px;
    border-radius: 8px;
    margin-bottom: 14px;
    background: #FFF4E0;
    border: 1px solid var(--gold);
    color: #7A5A12;
    font-size: var(--font-base);
    font-weight: 600;
}}

.gate-banner-approved {{
    background: #E8F5EE;
    border-color: var(--success);
    color: #1E5A38;
}}

.gate-banner-rejected {{
    background: #FBECEF;
    border-color: var(--danger);
    color: #8E2835;
}}

/* KPI Strip */
.kpi-grid {{
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 14px;
    margin-bottom: 16px;
}}
@media (max-width: 960px) {{
    .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
}}

.kpi-card {{
    background: var(--card-surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 16px 18px;
    box-shadow: 0 1px 2px rgba(11, 31, 58, 0.04);
}}

.kpi-label {{
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    color: var(--text-muted);
    margin-bottom: 6px;
}}

.kpi-value {{
    font-size: var(--font-h2);
    font-weight: 700;
    color: var(--navy-header);
    line-height: 1.25;
}}

.kpi-sub {{
    font-size: 13px;
    color: var(--text-muted);
    margin-top: 5px;
}}

.conf-bar-track {{
    width: 100%;
    height: 7px;
    background: #E6ECF4;
    border-radius: 4px;
    overflow: hidden;
    margin-top: 8px;
}}

.conf-bar-fill {{
    height: 100%;
    border-radius: 4px;
}}

/* Cards & Bordered Streamlit Containers */
.corp-card {{
    background: var(--card-surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 18px 20px;
    margin-bottom: 14px;
    box-shadow: 0 1px 2px rgba(11, 31, 58, 0.04);
}}

[data-testid="stVerticalBlockBorderWrapper"] {{
    background: var(--card-surface);
    border: 1px solid var(--border) !important;
    border-radius: 8px !important;
    padding: 16px 18px !important;
    box-shadow: 0 1px 2px rgba(11, 31, 58, 0.04);
    margin-bottom: 12px;
}}

.card-heading {{
    font-size: var(--font-h3);
    font-weight: 700;
    color: var(--navy-header);
    margin: 0 0 12px 0;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--border);
}}

.field-row {{ margin-bottom: 12px; }}
.field-label {{
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    color: var(--text-muted);
    margin-bottom: 3px;
}}
.field-body {{
    font-size: var(--font-base);
    line-height: 1.55;
    color: var(--text-primary);
}}

/* Lineage breadcrumbs */
.lineage-strip {{
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 4px;
}}
.node-chip {{
    font-family: 'JetBrains Mono', Consolas, monospace;
    font-size: 13px;
    padding: 3px 9px;
    border-radius: 6px;
    background: #F5F7FA;
    border: 1px solid var(--border);
    color: var(--text-primary);
}}
.node-chip-root {{
    background: #FBECEF;
    border-color: var(--danger);
    color: #8E2835;
    font-weight: 600;
}}
.node-chip-symptom {{
    background: #FFF4E0;
    border-color: var(--gold);
    color: #7A5A12;
    font-weight: 600;
}}
.arrow-sep {{ color: var(--text-muted); font-size: 13px; }}

/* Semantic Status Chips */
.status-chip {{
    font-family: 'JetBrains Mono', Consolas, monospace;
    font-size: 11.5px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 4px;
    text-transform: uppercase;
    display: inline-block;
}}
.chip-supported, .chip-low, .chip-pass {{
    background: #E8F5EE;
    color: #2E7D4F;
    border: 1px solid #B7DEC7;
}}
.chip-refuted, .chip-high, .chip-fail {{
    background: #FBECEF;
    color: #B23A48;
    border: 1px solid #E8B9C0;
}}
.chip-open, .chip-medium, .chip-unknown {{
    background: #FFF4E0;
    color: #7A5A12;
    border: 1px solid #E5C17B;
}}

/* Hypothesis Cards */
.hyp-card {{
    background: var(--card-surface);
    border: 1px solid var(--border);
    border-left: 4px solid var(--border);
    border-radius: 8px;
    padding: 14px 16px;
    margin-bottom: 10px;
}}
.hyp-supported {{ border-left-color: var(--success); }}
.hyp-open {{ border-left-color: var(--gold); }}
.hyp-refuted {{ border-left-color: var(--danger); }}
.hyp-header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    margin-bottom: 6px;
}}
.hyp-title {{ font-size: var(--font-base); font-weight: 600; color: var(--navy-header); }}
.hyp-meta {{ font-size: 13.5px; color: var(--text-primary); line-height: 1.5; }}
.hyp-notes {{ font-size: 13px; color: var(--text-muted); margin-top: 4px; }}
.eid-pill {{
    font-family: 'JetBrains Mono', Consolas, monospace;
    font-size: 12px;
    background: #EDF3FA;
    color: var(--primary);
    border: 1px solid #C5D5E8;
    padding: 1px 6px;
    border-radius: 4px;
    margin-right: 4px;
}}
.eid-pill-against {{
    background: #FBECEF;
    color: var(--danger);
    border-color: #E8B9C0;
}}

/* Wrapped HTML Tables (no clipping on projector) */
.corp-table-wrap {{
    width: 100%;
    overflow-x: auto;
}}
table.corp-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: var(--font-table);
    color: var(--text-primary);
}}
table.corp-table th {{
    text-align: left;
    background: #F5F7FA;
    color: var(--navy-header);
    font-weight: 600;
    padding: 10px 12px;
    border-bottom: 2px solid var(--border);
    white-space: nowrap;
}}
table.corp-table td {{
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
    white-space: normal;
    word-break: break-word;
    line-height: 1.45;
}}
table.corp-table td.col-wide {{
    min-width: 280px;
}}

/* Tabs with Navy active underline */
.stTabs [data-baseweb="tab-list"] {{
    gap: 24px;
    border-bottom: 2px solid var(--border);
    background: transparent;
    margin-bottom: 16px;
}}
.stTabs [data-baseweb="tab"] {{
    font-size: var(--font-base);
    font-weight: 500;
    color: var(--text-muted);
    padding: 10px 4px;
    background: transparent;
}}
.stTabs [aria-selected="true"] {{
    color: var(--navy-header) !important;
    font-weight: 700 !important;
    border-bottom: 3px solid var(--primary) !important;
}}

/* Approval Action Buttons (40px tall) */
.stButton > button {{
    min-height: 40px;
    border-radius: 6px;
    font-weight: 600;
    font-size: 14px;
}}
[data-testid="stColumn"]:has(.btn-approve-marker) button,
[data-testid="column"]:has(.btn-approve-marker) button {{
    background-color: var(--primary) !important;
    color: #FFFFFF !important;
    border: 1px solid var(--primary) !important;
}}
[data-testid="stColumn"]:has(.btn-reject-marker) button,
[data-testid="column"]:has(.btn-reject-marker) button {{
    background-color: #FFFFFF !important;
    color: var(--danger) !important;
    border: 1px solid var(--danger) !important;
}}
[data-testid="stColumn"]:has(.btn-more-marker) button,
[data-testid="column"]:has(.btn-more-marker) button {{
    background-color: #FFFFFF !important;
    color: var(--text-primary) !important;
    border: 1px solid var(--border) !important;
}}

.sec-alert {{
    background: #FBECEF;
    border: 1px solid var(--danger);
    border-radius: 6px;
    padding: 10px 14px;
    margin-bottom: 8px;
    color: #8E2835;
    font-size: var(--font-table);
}}
</style>"""
    st.markdown(css, unsafe_allow_html=True)


def _conf_color(label: str) -> str:
    return {"High": "#2E7D4F", "Medium": "#C8963E", "Low": "#B23A48"}.get(label, "#5B6B80")


def _render_html_table(
    headers: list[str],
    rows: list[list[str]],
    mono_cols: set[int] | None = None,
    wide_cols: set[int] | None = None,
    raw_html_cols: set[int] | None = None,
) -> str:
    mono_cols = mono_cols or set()
    wide_cols = wide_cols or set()
    raw_html_cols = raw_html_cols or set()
    ths = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    trs: list[str] = []
    for row in rows:
        tds: list[str] = []
        for idx, cell in enumerate(row):
            cls_parts = []
            if idx in mono_cols:
                cls_parts.append("mono")
            if idx in wide_cols:
                cls_parts.append("col-wide")
            cls_attr = f' class="{" ".join(cls_parts)}"' if cls_parts else ""
            val_html = cell if idx in raw_html_cols else html.escape(str(cell))
            tds.append(f"<td{cls_attr}>{val_html}</td>")
        trs.append(f"<tr>{''.join(tds)}</tr>")
    return f'<div class="corp-table-wrap"><table class="corp-table"><thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'


def _build_header_html(
    incident_id: str,
    subtitle: str,
    writes_performed: int,
    mode_badge: str,
    chain_valid: bool,
) -> str:
    ro_chip = f'<span class="hdr-chip hdr-chip-verified">READ-ONLY: {writes_performed} writes</span>'
    mode_chip = f'<span class="hdr-chip hdr-chip-mode">MODE: {html.escape(mode_badge)}</span>'
    chain_cls = "hdr-chip-verified" if chain_valid else "hdr-chip-danger"
    chain_txt = "AUDIT HASH-CHAIN: Verified" if chain_valid else "AUDIT HASH-CHAIN: Tampered"
    chain_chip = f'<span class="hdr-chip {chain_cls}">{chain_txt}</span>'

    return (
        '<div class="header-bar">'
        '<div class="header-left">'
        '<span class="brand-name">PulseRCA</span>'
        f'<span class="incident-id-chip">{html.escape(incident_id)}</span>'
        f'<span class="scenario-subtitle">{html.escape(subtitle)}</span>'
        '</div>'
        f'<div class="header-pills">{ro_chip}{mode_chip}{chain_chip}</div>'
        '</div>'
    )


def _render_metric_chart(df: pd.DataFrame, component: str, metric: str, onset_ts: str, baseline_val: float) -> None:
    if df is None or df.empty:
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

    band = alt.Chart(band_df).mark_rect(color="#FBECEF", opacity=0.65).encode(
        x="start:T", x2="end:T", y=alt.Y("y1:Q"), y2=alt.Y2("y2:Q")
    )
    onset_rule = alt.Chart(pd.DataFrame([{"onset": onset_dt}])).mark_rule(
        color="#B23A48", strokeDash=[5, 3], strokeWidth=1.8
    ).encode(x="onset:T")
    base_rule = alt.Chart(rule_df).mark_rule(
        color="#5B6B80", strokeDash=[3, 3], strokeWidth=1.2
    ).encode(y="baseline:Q")
    line = alt.Chart(df_plot).mark_line(strokeWidth=2.3).encode(
        x=alt.X(
            "dt:T",
            title="Time (UTC)",
            axis=alt.Axis(format="%H:%M", labelColor="#1B2A41", titleColor="#1B2A41", labelFontSize=12, titleFontSize=13, gridColor="#E6ECF4", domainColor="#D5DCE6"),
        ),
        y=alt.Y(
            "value:Q",
            title=f"{component}.{metric}",
            scale=alt.Scale(domain=[y_min - pad, y_max + pad]),
            axis=alt.Axis(labelColor="#1B2A41", titleColor="#1B2A41", labelFontSize=12, titleFontSize=13, gridColor="#E6ECF4", domainColor="#D5DCE6"),
        ),
        color=alt.Color(
            "phase:N",
            scale=alt.Scale(domain=["Baseline", "Incident"], range=["#1F4E79", "#B23A48"]),
            legend=alt.Legend(title=None, orient="top-right", labelColor="#1B2A41", labelFontSize=12),
        ),
        tooltip=[
            alt.Tooltip("ts:N", title="Timestamp (UTC)"),
            alt.Tooltip("value:Q", title="Value", format=",.4f"),
            alt.Tooltip("phase:N", title="Window"),
        ],
    )
    chart = (
        (band + base_rule + line + onset_rule)
        .properties(height=330, background="#FFFFFF")
        .configure_view(strokeWidth=0, fill="#FFFFFF")
    )
    st.altair_chart(chart, use_container_width=True)


def _run_live_selection(
    source_kind: str,
    scenario_id: int,
    custom_seed: int,
    injection_demo: bool,
    mode_choice: str,
) -> UIViewState:
    force_offline = mode_choice == "offline"
    tmp_dir: Path | None = None
    try:
        if source_kind == "Replay Saved Trace (Offline)":
            trace_file = TRACES_DIR / ("adversarial_s2_trace.json" if injection_demo else f"scenario_{scenario_id}_trace.json")
            if not trace_file.exists():
                raise FileNotFoundError(f"Saved trace not found: {trace_file}. Run `scripts/traces.ps1` first.")
            return _load_replay_trace(trace_file)

        if source_kind == "Custom Anomaly (Seeded)":
            tmp_dir = Path(tempfile.mkdtemp(prefix="pulserca_ui_custom_"))
            db_path, logs_dir, _ = generate_custom_incident(tmp_dir, seed=int(custom_seed))
            res: PipelineRunResult = run_pulserca(
                scenario_id=None,
                db_path=db_path,
                logs_dir=logs_dir,
                force_offline=force_offline,
                mode=mode_choice,
            )
            primary_sig = res.incident.signals[0]
            df = _load_metric_window(db_path, primary_sig.component, primary_sig.metric, hours=12)
            return UIViewState(
                incident=res.incident,
                investigation=res.investigation,
                diagnosis=res.diagnosis,
                remediation_plan=res.remediation_plan,
                gate_state=res.gate.state.value,
                db_hash_short=res.db_sha256_after[:12],
                hash_ok=(res.db_sha256_before == res.db_sha256_after),
                is_replay=False,
                telemetry_df=df,
                audit_file_used=AUDIT_LOG_PATH,
            )

        if injection_demo:
            tmp_dir = Path(tempfile.mkdtemp(prefix="pulserca_ui_adv_"))
            db_path, logs_dir = create_adversarial_scenario_copy(scenario_id, tmp_dir)
            res = run_pulserca(
                scenario_id=scenario_id,
                db_path=db_path,
                logs_dir=logs_dir,
                force_offline=force_offline,
                mode=mode_choice,
            )
            primary_sig = res.incident.signals[0]
            df = _load_metric_window(db_path, primary_sig.component, primary_sig.metric, hours=12)
        else:
            paths = get_scenario_paths(scenario_id)
            if not paths.db_path.exists():
                raise FileNotFoundError(f"Database missing at {paths.db_path}. Run `scripts/data.ps1` first.")
            res = run_pulserca(
                scenario_id=scenario_id,
                force_offline=force_offline,
                mode=mode_choice,
            )
            df = None

        return UIViewState(
            incident=res.incident,
            investigation=res.investigation,
            diagnosis=res.diagnosis,
            remediation_plan=res.remediation_plan,
            gate_state=res.gate.state.value,
            db_hash_short=res.db_sha256_after[:12],
            hash_ok=(res.db_sha256_before == res.db_sha256_after),
            is_replay=False,
            telemetry_df=df,
            audit_file_used=AUDIT_LOG_PATH,
        )
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    st.set_page_config(page_title="PulseRCA Incident Console", layout="wide", initial_sidebar_state="expanded")

    with st.sidebar:
        st.markdown('<div class="sidebar-brand">PulseRCA</div><div class="sidebar-sub">Enterprise Incident Console</div>', unsafe_allow_html=True)

        st.markdown('<div class="sidebar-section-label">Display</div>', unsafe_allow_html=True)
        presentation_mode = st.toggle(
            "Presentation mode",
            value=False,
            help="Increases font sizes by ~15% and hides secondary technical tables for projector demos.",
        )

        st.markdown('<div class="sidebar-section-label">Incident Source</div>', unsafe_allow_html=True)
        source_kind = st.radio(
            "Source",
            ["Fixed Scenario (S1-S6)", "Custom Anomaly (Seeded)", "Replay Saved Trace (Offline)"],
            label_visibility="collapsed",
        )

        scenario_id = 2
        custom_seed = 101
        if source_kind == "Custom Anomaly (Seeded)":
            custom_seed = int(st.number_input("Random seed", min_value=1, max_value=99999, value=101, step=1))
        else:
            scenario_options = {f"S{sid} — {name}": sid for sid, name in SCENARIO_NAMES.items()}
            selected_label = st.selectbox("Scenario", list(scenario_options.keys()), index=1, label_visibility="collapsed")
            scenario_id = scenario_options[selected_label]
            if not presentation_mode:
                st.caption(SCENARIO_DESCRIPTIONS[scenario_id])

        st.markdown('<div class="sidebar-section-label">Execution & Security</div>', unsafe_allow_html=True)
        injection_demo = st.toggle(
            "Injection demo",
            value=False,
            help="Injects prompt-injection attempts into logs and change_events to prove read-only resilience.",
        )

        has_key = bool(get_anthropic_api_key())
        mode_choice = st.radio(
            "Investigator Mode",
            ["offline", "llm"],
            index=0,
            format_func=lambda m: "Offline (Deterministic)" if m == "offline" else ("LLM (Claude Tool-Use)" if has_key else "LLM (Fallback -> Offline)"),
            disabled=(source_kind == "Replay Saved Trace (Offline)"),
        )

        run_btn = st.button("Run / Load Analysis", type="primary", use_container_width=True)

        if not presentation_mode:
            audit_stats_sb = _read_audit_stats(AUDIT_LOG_PATH)
            st.markdown('<div class="sidebar-section-label">Read-Only Controls</div>', unsafe_allow_html=True)
            st.markdown(
                '<div class="sidebar-card">'
                '<div><strong>SQLite:</strong> <span class="mono">?mode=ro</span> + <span class="mono">query_only=ON</span></div>'
                '<div><strong>SQL Gate:</strong> <span class="mono">sqlglot</span> single-SELECT</div>'
                '<div><strong>Allowlist:</strong> 8 read-only tools</div>'
                f'<div><strong>Writes:</strong> {audit_stats_sb["writes_performed"]}</div>'
                '</div>',
                unsafe_allow_html=True,
            )

    _inject_styles(presentation_mode=presentation_mode)

    selection_key = (source_kind, scenario_id, custom_seed, injection_demo, mode_choice)
    if "view_state" not in st.session_state or run_btn or st.session_state.get("selection_key") != selection_key:
        try:
            with st.spinner("Running Stage A -> B -> C -> D (read-only)..."):
                vs = _run_live_selection(source_kind, scenario_id, custom_seed, injection_demo, mode_choice)
            st.session_state["view_state"] = vs
            st.session_state["selection_key"] = selection_key
            st.session_state.pop("decision_record", None)
        except Exception as exc:
            st.error(f"Could not run or load PulseRCA pipeline: {exc}")
            return

    vs: UIViewState = st.session_state["view_state"]
    inc = vs.incident
    inv = vs.investigation
    diag = vs.diagnosis
    plan = vs.remediation_plan
    audit_stats = _read_audit_stats(vs.audit_file_used)

    mode_badge = "LLM" if diag.mode in {"llm", "claude"} else "Offline"
    subtitle = (
        f"Replay · Scenario {diag.scenario_id}" if vs.is_replay
        else (f"Custom Seed {custom_seed}" if source_kind == "Custom Anomaly (Seeded)" else f"Scenario {scenario_id}: {SCENARIO_NAMES.get(scenario_id, '')}")
    )

    # Top Navy Header with ONLY 3 status chips
    st.markdown(
        _build_header_html(
            incident_id=diag.incident_id,
            subtitle=subtitle,
            writes_performed=audit_stats["writes_performed"],
            mode_badge=mode_badge,
            chain_valid=audit_stats["chain_valid"],
        ),
        unsafe_allow_html=True,
    )

    # Approval Gate Banner
    dec_rec: HumanDecisionRecord | None = st.session_state.get("decision_record")
    current_gate = dec_rec.decision if dec_rec else vs.gate_state
    if current_gate == "APPROVED":
        st.markdown(
            f'<div class="gate-banner gate-banner-approved">'
            f'<span>&#10003; Approved by {html.escape(dec_rec.approver)} ({html.escape(dec_rec.timestamp)}). Handoff ticket emitted; 0 platform changes applied.</span>'
            f'<span class="mono">APPROVED</span></div>',
            unsafe_allow_html=True,
        )
    elif current_gate in {"REJECTED", "NEEDS_MORE_INVESTIGATION"}:
        st.markdown(
            f'<div class="gate-banner gate-banner-rejected">'
            f'<span>&#9888; Decision recorded: {html.escape(current_gate)} by {html.escape(dec_rec.approver)}. 0 platform changes applied.</span>'
            f'<span class="mono">{html.escape(current_gate)}</span></div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div class="gate-banner">'
            '<span>&#9888; Agent stopped: awaiting human approval. No changes have been applied.</span>'
            '<span class="mono">AWAITING_APPROVAL</span></div>',
            unsafe_allow_html=True,
        )

    if diag.fallback_reason:
        st.warning(f"Mode notice: {diag.fallback_reason}")

    # KPI Strip
    conf_color = _conf_color(diag.confidence_label)
    conf_pct = int(round(diag.confidence * 100))
    st.markdown(
        '<div class="kpi-grid">'
        '<div class="kpi-card">'
        '<div class="kpi-label">Root Cause Category</div>'
        f'<div class="kpi-value mono">{html.escape(diag.category)}</div>'
        f'<div class="kpi-sub">Severity: {html.escape(inc.severity.upper())} · {len(inc.signals)} signals</div>'
        '</div>'
        '<div class="kpi-card">'
        '<div class="kpi-label">Attributed Component</div>'
        f'<div class="kpi-value mono">{html.escape(diag.where_component)}</div>'
        f'<div class="kpi-sub">Blast radius: {len(diag.blast_radius)} downstream assets</div>'
        '</div>'
        '<div class="kpi-card">'
        '<div class="kpi-label">Calibrated Confidence</div>'
        f'<div class="kpi-value" style="color:{conf_color};">{diag.confidence:.2f} ({html.escape(diag.confidence_label)})</div>'
        f'<div class="conf-bar-track"><div class="conf-bar-fill" style="width:{conf_pct}%;background:{conf_color};"></div></div>'
        '</div>'
        '<div class="kpi-card">'
        '<div class="kpi-label">Estimated Onset (UTC)</div>'
        f'<div class="kpi-value mono">{html.escape(diag.estimated_onset_ts)}</div>'
        f'<div class="kpi-sub">Proposed actions: {len(plan.actions)} (advisory)</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    tab_diag, tab_rem, tab_detect, tab_invest, tab_audit = st.tabs(
        [
            "Diagnosis & Lineage",
            "Remediation & Approval Gate",
            "Detection Telemetry",
            "Investigation & Security",
            "Audit Trail",
        ]
    )

    # ------------------------------------------------------------------
    # Tab 1: Diagnosis & Lineage
    # ------------------------------------------------------------------
    with tab_diag:
        col_left, col_right = st.columns([1.3, 1.0], gap="medium")
        with col_left:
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
                '<div class="corp-card">'
                '<h3 class="card-heading">Executive Diagnosis</h3>'
                f'<div class="field-row"><div class="field-label">Summary</div><div class="field-body">{html.escape(diag.summary)}</div></div>'
                f'<div class="field-row"><div class="field-label">Root Cause (What)</div><div class="field-body">{html.escape(diag.root_cause)}</div></div>'
                f'<div class="field-row"><div class="field-label">Causal Explanation (Why)</div><div class="field-body">{html.escape(diag.why)}</div></div>'
                f'<div class="field-row"><div class="field-label">Propagation Path (Where)</div><div class="lineage-strip">{lineage_html}</div></div>'
                f'<div class="field-row" style="margin-bottom:0;"><div class="field-label">Downstream Blast Radius</div><div class="lineage-strip">{blast_html}</div></div>'
                '</div>',
                unsafe_allow_html=True,
            )

            if diag.causal_chain:
                chain_rows = [[c.ts, c.component, c.event, c.evidence_id] for c in diag.causal_chain]
                chain_tbl = _render_html_table(
                    ["Timestamp (UTC)", "Component", "Event", "Evidence"],
                    chain_rows,
                    mono_cols={0, 1, 3},
                    wide_cols={2},
                )
                st.markdown(
                    f'<div class="corp-card"><h3 class="card-heading">Causal Timeline</h3>{chain_tbl}</div>',
                    unsafe_allow_html=True,
                )

            if diag.evidence and not presentation_mode:
                ev_rows = [[e.evidence_id, e.relation, e.source, e.finding] for e in diag.evidence]
                ev_tbl = _render_html_table(
                    ["ID", "Relation", "Source", "Finding"],
                    ev_rows,
                    mono_cols={0, 2},
                    wide_cols={3},
                )
                st.markdown(
                    f'<div class="corp-card"><h3 class="card-heading">Cited Evidence</h3>{ev_tbl}</div>',
                    unsafe_allow_html=True,
                )

        with col_right:
            with st.container(border=True):
                st.markdown('<h3 class="card-heading">Lineage Propagation Graph</h3>', unsafe_allow_html=True)
                st.graphviz_chart(
                    _build_lineage_dot(diag.lineage_path, diag.where_component, inc.primary_component, diag.blast_radius),
                    use_container_width=True,
                )
                st.caption("Red: root cause | Amber: symptom | Blue: propagation path | Gray: unaffected siblings")

            if not presentation_mode:
                bd = diag.rubric_breakdown
                rubric_rows = [
                    ["Corroborating Modalities", f"+{bd.independent_sources_score:.2f}"],
                    ["Temporal Alignment", f"+{bd.temporal_alignment_score:.2f}"],
                    ["Alternatives Refuted", f"+{bd.alternatives_refuted_score:.2f}"],
                    ["Mechanism Explained", f"+{bd.mechanism_explained_score:.2f}"],
                    ["Contradiction Penalty", f"-{bd.contradiction_penalty:.2f}"],
                    ["Single-Source Penalty", f"-{bd.single_source_penalty:.2f}"],
                    ["Competing Unrefuted Penalty", f"-{bd.competing_hypotheses_penalty:.2f}"],
                    ["Final Calibrated Score", f"{bd.final_confidence:.2f} ({diag.confidence_label})"],
                ]
                rubric_tbl = _render_html_table(["Rubric Factor", "Score"], rubric_rows, mono_cols={1})
                st.markdown(
                    f'<div class="corp-card"><h3 class="card-heading">Confidence Rubric Breakdown</h3>{rubric_tbl}'
                    f'<div class="hyp-notes" style="margin-top:10px;">{html.escape(diag.confidence_rationale)}</div></div>',
                    unsafe_allow_html=True,
                )

    # ------------------------------------------------------------------
    # Tab 2: Stage D Remediation Plan & Human Approval Gate
    # ------------------------------------------------------------------
    with tab_rem:
        if plan.no_corrective_action_reason:
            st.warning(f"Low-Confidence Safeguard: {plan.no_corrective_action_reason}")

        with st.container(border=True):
            st.markdown(f'<h3 class="card-heading">Stage D Remediation Plan ({len(plan.actions)} Ranked Advisory Actions)</h3>', unsafe_allow_html=True)
            for act in plan.actions:
                with st.expander(
                    f"Rank {act.rank}: {act.title} [{act.type}] · Risk: {act.risk_level} · Conf: {act.confidence:.2f}",
                    expanded=(act.rank == 1),
                ):
                    risk_cls = f"chip-{act.risk_level.lower()}"
                    st.markdown(
                        f'<span class="status-chip {risk_cls}">RISK: {html.escape(act.risk_level)}</span> '
                        f'&nbsp; Owner: <span class="mono">{html.escape(act.suggested_owner)}</span> · '
                        f'Effort: <span class="mono">{html.escape(act.estimated_effort)}</span> · '
                        f'Evidence: <span class="mono">{html.escape(", ".join(act.supporting_evidence_ids))}</span>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(f"**Action:** {act.description}")
                    st.markdown(f"**Risk Rationale:** {act.risk_rationale}")
                    st.markdown(
                        f"**Impact:** Affected `{', '.join(act.impact.affected_assets)}` | "
                        f"Blast radius `{', '.join(act.impact.downstream_blast_radius) or 'Isolated'}` | "
                        f"Downtime: `{act.impact.estimated_downtime}` | {act.impact.expected_business_effect}"
                    )
                    pre_rows = []
                    for p in act.preconditions:
                        p_cls = f"chip-{p.status}"
                        badge = f'<span class="status-chip {p_cls}">{html.escape(p.status.upper())}</span>'
                        pre_rows.append([p.name, badge, p.verification_detail, ", ".join(p.evidence_ids)])
                    pre_tbl = _render_html_table(
                        ["Precondition", "Status", "Verification Detail", "Evidence"],
                        pre_rows,
                        mono_cols={0, 3},
                        wide_cols={2},
                        raw_html_cols={1},
                    )
                    st.markdown(f"**Preconditions (Read-Only Verified):**{pre_tbl}", unsafe_allow_html=True)
                    st.markdown(
                        f"**Validation:** `{act.validation_approach.component}.{act.validation_approach.metric}` "
                        f"(baseline `{act.validation_approach.baseline_value}`) over `{act.validation_approach.observation_window}` — "
                        f"{act.validation_approach.success_threshold} *(verifier: `{act.validation_approach.verifier_role}`)*"
                    )
                    st.markdown(
                        f"**Rollback Plan (Max `{act.rollback_plan.max_time_to_rollback}`, Maker: `{act.rollback_plan.decision_maker}`):** "
                        + "; ".join(act.rollback_plan.steps)
                    )

        with st.container(border=True):
            st.markdown('<h3 class="card-heading">Human Approval Gate (Records Decision Only — Never Executes)</h3>', unsafe_allow_html=True)
            c_app, c_com = st.columns([1, 2])
            with c_app:
                approver = st.text_input("Approver name / handle", value="oncall-engineer")
            with c_com:
                comment = st.text_input("Approval / review comment", value="Reviewed evidence and rollback plan.")

            b1, b2, b3 = st.columns(3)
            per_action = {a.id: "APPROVED" for a in plan.actions}
            clicked_decision: str | None = None
            with b1:
                st.markdown('<span class="btn-approve-marker"></span>', unsafe_allow_html=True)
                if st.button("Approve", use_container_width=True, key="btn_approve"):
                    clicked_decision = "APPROVED"
            with b2:
                st.markdown('<span class="btn-reject-marker"></span>', unsafe_allow_html=True)
                if st.button("Reject", use_container_width=True, key="btn_reject"):
                    clicked_decision = "REJECTED"
            with b3:
                st.markdown('<span class="btn-more-marker"></span>', unsafe_allow_html=True)
                if st.button("Request more investigation", use_container_width=True, key="btn_more"):
                    clicked_decision = "NEEDS_MORE_INVESTIGATION"

            if clicked_decision:
                try:
                    gate_obj = ApprovalGateMachine(incident_id=diag.incident_id, initial_state=GateState.AWAITING_APPROVAL)
                    rec = record_decision(
                        incident_id=diag.incident_id,
                        decision=clicked_decision,
                        approver=approver,
                        comment=comment,
                        per_action_decisions=per_action if clicked_decision == "APPROVED" else {a.id: clicked_decision for a in plan.actions},
                        approvals_dir=APPROVALS_DIR,
                        handoff_dir=HANDOFF_DIR,
                        diagnosis=diag,
                        plan=plan,
                        gate=gate_obj,
                    )
                    st.session_state["decision_record"] = rec
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not record decision: {exc}")

            if dec_rec is not None:
                st.success(f"Decision `{dec_rec.decision}` saved to `approvals/{diag.incident_id}.json` (platform writes: {dec_rec.writes_to_platform}).")
                if dec_rec.handoff_path and Path(dec_rec.handoff_path).exists():
                    with st.expander(f"Change Management Handoff Ticket: {Path(dec_rec.handoff_path).name}", expanded=True):
                        st.markdown(Path(dec_rec.handoff_path).read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Tab 3: Stage A Detection Telemetry
    # ------------------------------------------------------------------
    with tab_detect:
        sig_labels = [f"{s.signal_id} · {s.component}.{s.metric} ({s.deviation:+.1f}σ)" for s in inc.signals]
        chosen_idx = st.selectbox("Select detected signal", range(len(sig_labels)), format_func=lambda i: sig_labels[i])
        chosen_sig = inc.signals[chosen_idx]

        df_chart = vs.telemetry_df
        if not vs.is_replay and source_kind == "Fixed Scenario (S1-S6)" and not injection_demo:
            df_chart = _load_metric_window(get_scenario_paths(scenario_id).db_path, chosen_sig.component, chosen_sig.metric, hours=12)

        with st.container(border=True):
            st.markdown('<h3 class="card-heading">12-Hour Metric Telemetry vs Seasonality Baseline</h3>', unsafe_allow_html=True)
            _render_metric_chart(df_chart, chosen_sig.component, chosen_sig.metric, chosen_sig.start_ts, chosen_sig.baseline)

        sig_rows = [
            [
                s.signal_id,
                s.component,
                s.metric,
                s.start_ts,
                s.severity.upper(),
                f"{s.deviation:+.1f}σ",
                f"{s.baseline}",
                f"{s.current_value}",
                s.detection_method,
            ]
            for s in inc.signals
        ]
        sig_tbl = _render_html_table(
            ["Signal", "Component", "Metric", "Start TS", "Severity", "Deviation", "Baseline", "Current", "Method"],
            sig_rows,
            mono_cols={0, 1, 2, 3, 5, 6, 7},
            wide_cols={8},
        )
        st.markdown(
            f'<div class="corp-card"><h3 class="card-heading">Correlated Stage A Signals</h3>{sig_tbl}</div>',
            unsafe_allow_html=True,
        )

    # ------------------------------------------------------------------
    # Tab 4: Investigation Trace & Security Findings
    # ------------------------------------------------------------------
    with tab_invest:
        if diag.security_findings:
            sec_items = "".join(f'<div class="sec-alert">{html.escape(sf)}</div>' for sf in diag.security_findings)
            st.markdown(
                f'<div class="corp-card"><h3 class="card-heading">Security Findings (Prompt-Injection Attempts Flagged &amp; Ignored)</h3>{sec_items}</div>',
                unsafe_allow_html=True,
            )

        col_h, col_t = st.columns([1.0, 1.2], gap="medium")
        with col_h:
            hyp_cards_html: list[str] = []
            for h in inv.hypotheses:
                card_cls = f"hyp-card hyp-{h.status}"
                tag_cls = f"status-chip chip-{h.status}"
                for_pills = "".join(f'<span class="eid-pill">{html.escape(e)}</span>' for e in h.evidence_for) or "None"
                against_pills = "".join(f'<span class="eid-pill eid-pill-against">{html.escape(e)}</span>' for e in h.evidence_against) or "None"
                notes_html = "" if presentation_mode else f'<div class="hyp-notes">{html.escape(h.confidence_notes)}</div>'
                hyp_cards_html.append(
                    f'<div class="{card_cls}">'
                    '<div class="hyp-header">'
                    f'<span class="hyp-title"><span class="mono">{html.escape(h.id)}</span> · {html.escape(h.category)} (<span class="mono">{html.escape(h.target_component)}</span>)</span>'
                    f'<span class="{tag_cls}">{html.escape(h.status.upper())}</span>'
                    '</div>'
                    f'<div class="hyp-meta" style="margin-bottom:6px;">{html.escape(h.statement)}</div>'
                    f'<div class="hyp-meta"><strong>For:</strong> {for_pills} &nbsp; <strong>Against:</strong> {against_pills}</div>'
                    f'{notes_html}'
                    '</div>'
                )
            st.markdown(
                f'<div class="corp-card"><h3 class="card-heading">Structured Hypothesis Board</h3>{"".join(hyp_cards_html)}</div>',
                unsafe_allow_html=True,
            )

        with col_t:
            trace_rows = [[str(t.step), t.evidence_id, t.tool, f"{t.duration_ms}", t.summary] for t in inv.trace]
            trace_tbl = _render_html_table(
                ["Step", "ID", "Tool", "ms", "Finding"],
                trace_rows,
                mono_cols={0, 1, 2, 3},
                wide_cols={4},
            )
            st.markdown(
                f'<div class="corp-card"><h3 class="card-heading">Read-Only Tool Trace ({len(inv.evidence)} Evidence Items)</h3>{trace_tbl}</div>',
                unsafe_allow_html=True,
            )

            if not presentation_mode and inv.evidence:
                with st.container(border=True):
                    st.markdown('<h3 class="card-heading">Inspect Raw Evidence Payload</h3>', unsafe_allow_html=True)
                    ev_options = [f"{e.evidence_id} · {e.tool} ({e.source})" for e in inv.evidence]
                    sel_ev_idx = st.selectbox("Evidence Item", range(len(ev_options)), format_func=lambda i: ev_options[i], label_visibility="collapsed")
                    sel_ev = inv.evidence[sel_ev_idx]
                    st.caption(f"SHA-256 hash: `{sel_ev.result_hash}` · Duration: `{sel_ev.duration_ms} ms`")
                    st.json(sel_ev.data)

    # ------------------------------------------------------------------
    # Tab 5: Audit Trail (detailed checksums, call counts, hash chain)
    # ------------------------------------------------------------------
    with tab_audit:
        sec_count = len(diag.security_findings)
        audit_summary_rows = [
            ["Audit File", str(vs.audit_file_used)],
            ["Hash-Chain Status", audit_stats["chain_msg"]],
            ["Total Audited Calls", str(audit_stats["total_calls"])],
            ["Blocked Tool Attempts", str(audit_stats["blocked_calls"])],
            ["Platform Writes Performed", str(audit_stats["writes_performed"])],
            ["Target DB SHA-256 (12 chars)", f"{vs.db_hash_short} ({'INTACT' if vs.hash_ok else 'CHANGED'})"],
            ["Prompt-Injection Attempts Ignored", str(sec_count)],
        ]
        summary_tbl = _render_html_table(["Audit Property", "Verified Value"], audit_summary_rows, mono_cols={1}, wide_cols={1})
        st.markdown(
            f'<div class="corp-card"><h3 class="card-heading">Read-Only &amp; Integrity Summary</h3>{summary_tbl}</div>',
            unsafe_allow_html=True,
        )

        if audit_stats["entries"]:
            audit_rows = [
                [
                    str(e.get("timestamp", "")),
                    str(e.get("evidence_id") or "-"),
                    str(e.get("tool", "")),
                    str(e.get("status", "")),
                    str(e.get("duration_ms", "")),
                    str(e.get("writes_performed", 0)),
                    str(e.get("prev_hash", ""))[:12],
                    str(e.get("entry_hash", ""))[:12],
                ]
                for e in audit_stats["entries"]
            ]
            audit_tbl = _render_html_table(
                ["Timestamp", "ID", "Tool", "Status", "ms", "Writes", "Prev Hash", "Entry Hash"],
                audit_rows,
                mono_cols={0, 1, 2, 4, 5, 6, 7},
            )
            st.markdown(
                f'<div class="corp-card"><h3 class="card-heading">Hash-Chained Audit Entries (Latest 100)</h3>{audit_tbl}</div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No audit records found yet.")


if __name__ == "__main__":
    main()
