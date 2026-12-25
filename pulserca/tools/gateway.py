"""Single read-only tool gateway with allowlist, URI mode=ro SQLite, and append-only audit log."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from pulserca.config import AUDIT_LOG_PATH
from pulserca.models import EvidenceRecord
from pulserca.tools.sql_validator import SQLValidationError, validate_and_limit_sql


ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "query_metrics",
        "compare_to_baseline",
        "search_logs",
        "get_lineage",
        "list_changes",
        "get_schema_history",
        "get_job_runs",
        "run_select",
    }
)


class ToolNotAllowedError(PermissionError):
    """Raised when attempting to invoke a tool outside the strict allowlist."""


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


def _parse_window_minutes(window: str) -> int:
    m = re.fullmatch(r"\s*(\d+)\s*([mhd])\s*", window.lower())
    if not m:
        raise ValueError(f"Invalid window specification '{window}'. Expected e.g. '120m', '3h', '1d'.")
    val = int(m.group(1))
    unit = m.group(2)
    mult = {"m": 1, "h": 60, "d": 1440}[unit]
    return max(1, val * mult)


class ReadOnlyGateway:
    """Enforces read-only access, allowlist, evidence IDs, and audit logging."""

    def __init__(
        self,
        db_path: Path,
        logs_dir: Path,
        audit_path: Path = AUDIT_LOG_PATH,
        query_timeout_sec: float = 2.0,
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.logs_dir = Path(logs_dir).resolve()
        self.audit_path = Path(audit_path).resolve()
        self.query_timeout_sec = query_timeout_sec
        self._evidence_seq = 0
        self._evidence_records: list[EvidenceRecord] = []

        if not self.db_path.exists():
            raise FileNotFoundError(f"Platform database not found: {self.db_path}")

        uri = f"file:{self.db_path.as_posix()}?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON;")
        self._conn.execute("PRAGMA temp_store = MEMORY;")

    @property
    def connection(self) -> sqlite3.Connection:
        """Expose underlying read-only SQLite connection (for testing read-only enforcement)."""
        return self._conn

    @property
    def evidence_records(self) -> list[EvidenceRecord]:
        return list(self._evidence_records)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> ReadOnlyGateway:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _next_evidence_id(self) -> str:
        self._evidence_seq += 1
        return f"E{self._evidence_seq}"

    def _last_audit_hash(self) -> str:
        if not self.audit_path.exists():
            return "GENESIS"
        last_line = ""
        with self.audit_path.open("r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s:
                    last_line = s
        if not last_line:
            return "GENESIS"
        try:
            rec = json.loads(last_line)
            return str(rec.get("entry_hash") or "GENESIS")
        except json.JSONDecodeError:
            return "GENESIS"

    def _append_audit(
        self,
        tool: str,
        args: dict[str, Any],
        result_obj: Any,
        duration_ms: float,
        evidence_id: str | None,
        status: str,
    ) -> str:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(result_obj, sort_keys=True, default=str)
        result_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]
        prev_hash = self._last_audit_hash()
        entry: dict[str, Any] = {
            "timestamp": _utc_now_iso(),
            "tool": tool,
            "args": args,
            "evidence_id": evidence_id,
            "result_hash": result_hash,
            "duration_ms": round(duration_ms, 3),
            "status": status,
            "read_only": True,
            "writes_performed": 0,
            "prev_hash": prev_hash,
        }
        canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"))
        entry["entry_hash"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return result_hash

    def _execute_select_with_timeout(
        self, sql: str, params: tuple[Any, ...] = ()
    ) -> tuple[list[str], list[dict[str, Any]]]:
        deadline = time.monotonic() + self.query_timeout_sec

        def _progress() -> int:
            return 1 if time.monotonic() > deadline else 0

        self._conn.set_progress_handler(_progress, 5000)
        try:
            cur = self._conn.execute(sql, params)
            cols = [desc[0] for desc in (cur.description or [])]
            rows = [dict(row) for row in cur.fetchall()]
            return cols, rows
        finally:
            self._conn.set_progress_handler(None, 0)

    def _max_metric_ts(self) -> str:
        row = self._conn.execute("SELECT MAX(ts) AS max_ts FROM metrics_timeseries").fetchone()
        if row is None or row["max_ts"] is None:
            return _utc_now_iso()
        return str(row["max_ts"])

    def call_tool(self, tool_name: str, **kwargs: Any) -> EvidenceRecord:
        """Invoke an allowlisted read-only tool, record audit entry, and return EvidenceRecord."""
        t0 = time.perf_counter()
        if tool_name not in ALLOWED_TOOLS:
            dur = (time.perf_counter() - t0) * 1000.0
            self._append_audit(
                tool=tool_name,
                args=kwargs,
                result_obj={"error": f"Tool '{tool_name}' is not in the read-only allowlist."},
                duration_ms=dur,
                evidence_id=None,
                status="blocked",
            )
            raise ToolNotAllowedError(f"Tool '{tool_name}' is not allowed.")

        dispatch = {
            "query_metrics": self._tool_query_metrics,
            "compare_to_baseline": self._tool_compare_to_baseline,
            "search_logs": self._tool_search_logs,
            "get_lineage": self._tool_get_lineage,
            "list_changes": self._tool_list_changes,
            "get_schema_history": self._tool_get_schema_history,
            "get_job_runs": self._tool_get_job_runs,
            "run_select": self._tool_run_select,
        }

        try:
            source, summary, data = dispatch[tool_name](**kwargs)
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            self._append_audit(
                tool=tool_name,
                args=kwargs,
                result_obj={"error": str(exc)},
                duration_ms=dur,
                evidence_id=None,
                status="error",
            )
            raise

        dur = (time.perf_counter() - t0) * 1000.0
        eid = self._next_evidence_id()
        result_hash = self._append_audit(
            tool=tool_name,
            args=kwargs,
            result_obj=data,
            duration_ms=dur,
            evidence_id=eid,
            status="ok",
        )
        record = EvidenceRecord(
            evidence_id=eid,
            tool=tool_name,
            args=kwargs,
            source=source,
            summary=summary,
            data=data,
            result_hash=result_hash,
            timestamp=_utc_now_iso(),
            duration_ms=round(dur, 3),
        )
        self._evidence_records.append(record)
        return record

    # ------------------------------------------------------------------
    # Tool implementations (all strictly read-only)
    # ------------------------------------------------------------------

    def _tool_query_metrics(
        self,
        component: str,
        metric: str,
        start: str,
        end: str,
        agg: str = "avg",
    ) -> tuple[str, str, dict[str, Any]]:
        agg_norm = agg.lower().strip()
        if agg_norm not in {"avg", "min", "max", "sum", "count", "latest", "series"}:
            raise ValueError(f"Unsupported aggregation '{agg}'.")

        _, rows = self._execute_select_with_timeout(
            """
            SELECT ts, value
            FROM metrics_timeseries
            WHERE component = ? AND metric = ? AND ts >= ? AND ts <= ?
            ORDER BY ts ASC
            LIMIT 2000
            """,
            (component, metric, start, end),
        )
        vals = [float(r["value"]) for r in rows]
        if not vals:
            stats = {"count": 0, "value": None}
            summary = f"{component}.{metric} had 0 datapoints in [{start}, {end}]."
        else:
            arr = np.asarray(vals, dtype=np.float64)
            agg_map = {
                "avg": float(np.mean(arr)),
                "min": float(np.min(arr)),
                "max": float(np.max(arr)),
                "sum": float(np.sum(arr)),
                "count": int(len(arr)),
                "latest": float(arr[-1]),
                "series": float(np.mean(arr)),
            }
            stats = {
                "count": len(vals),
                "agg": agg_norm,
                "value": round(agg_map[agg_norm], 4),
                "min": round(float(np.min(arr)), 4),
                "max": round(float(np.max(arr)), 4),
                "avg": round(float(np.mean(arr)), 4),
                "latest": round(float(arr[-1]), 4),
                "latest_ts": rows[-1]["ts"],
            }
            if agg_norm == "series":
                # Sample down to <= 60 points for LLM context efficiency
                step = max(1, len(rows) // 60)
                stats["points"] = rows[::step]
            summary = (
                f"{component}.{metric} ({agg_norm})={stats['value']} "
                f"(min={stats['min']}, avg={stats['avg']}, max={stats['max']}, n={stats['count']})."
            )
        return (
            f"metrics_timeseries:{component}.{metric}",
            summary,
            {"component": component, "metric": metric, "start": start, "end": end, **stats},
        )

    def _tool_compare_to_baseline(
        self,
        component: str,
        metric: str,
        window: str = "180m",
    ) -> tuple[str, str, dict[str, Any]]:
        win_mins = _parse_window_minutes(window)
        end_dt = _parse_iso(self._max_metric_ts())
        cur_start_dt = end_dt - timedelta(minutes=win_mins)

        _, rows = self._execute_select_with_timeout(
            """
            SELECT ts, value
            FROM metrics_timeseries
            WHERE component = ? AND metric = ?
            ORDER BY ts ASC
            """,
            (component, metric),
        )
        if not rows:
            raise ValueError(f"No timeseries found for {component}.{metric}.")

        cur_vals: list[float] = []
        base_vals: list[float] = []
        cur_hours = {(cur_start_dt + timedelta(minutes=m)).hour for m in range(0, win_mins + 1, 15)}

        for r in rows:
            dt = _parse_iso(r["ts"])
            val = float(r["value"])
            if dt >= cur_start_dt:
                cur_vals.append(val)
            else:
                # Seasonality-matched baseline (prior days in same hours of day)
                if dt.hour in cur_hours:
                    base_vals.append(val)

        if not base_vals:
            base_vals = [float(r["value"]) for r in rows[:-len(cur_vals)]] or cur_vals

        b_arr = np.asarray(base_vals, dtype=np.float64)
        c_arr = np.asarray(cur_vals, dtype=np.float64)

        b_med = float(np.median(b_arr))
        b_mean = float(np.mean(b_arr))
        b_mad = float(np.median(np.abs(b_arr - b_med)))
        robust_sigma = max(1.4826 * b_mad, float(np.std(b_arr)), 1e-4)

        c_mean = float(np.mean(c_arr))
        c_med = float(np.median(c_arr))
        c_max = float(np.max(c_arr))
        c_min = float(np.min(c_arr))

        z_mean = (c_mean - b_med) / robust_sigma
        pct_change = ((c_mean - b_mean) / max(abs(b_mean), 1e-6)) * 100.0

        data = {
            "component": component,
            "metric": metric,
            "window": window,
            "window_start": _fmt_iso(cur_start_dt),
            "window_end": _fmt_iso(end_dt),
            "baseline_median": round(b_med, 4),
            "baseline_mean": round(b_mean, 4),
            "baseline_robust_sigma": round(robust_sigma, 4),
            "current_mean": round(c_mean, 4),
            "current_median": round(c_med, 4),
            "current_min": round(c_min, 4),
            "current_max": round(c_max, 4),
            "z_score": round(z_mean, 2),
            "pct_change": round(pct_change, 2),
        }
        summary = (
            f"{component}.{metric} over last {window}: current_mean={data['current_mean']} vs "
            f"baseline_median={data['baseline_median']} (z={data['z_score']}, {data['pct_change']:+.1f}%)."
        )
        return f"baseline_comparison:{component}.{metric}", summary, data

    def _tool_search_logs(
        self,
        component: str,
        query: str = "",
        start: str = "1970-01-01T00:00:00Z",
        end: str = "2099-12-31T23:59:59Z",
        level: str | None = None,
        limit: int = 50,
    ) -> tuple[str, str, dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        if component in ("*", "all", ""):
            files = sorted(self.logs_dir.glob("*.jsonl"))
        else:
            target = self.logs_dir / f"{component}.jsonl"
            files = [target] if target.exists() else []

        matches: list[dict[str, Any]] = []
        q_lower = (query or "").strip().lower()
        lvl_upper = level.strip().upper() if level else None

        for lf in files:
            with lf.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    ts = rec.get("ts", "")
                    if ts < start or ts > end:
                        continue
                    if lvl_upper and str(rec.get("level", "")).upper() != lvl_upper:
                        continue
                    if q_lower:
                        haystack = f"{rec.get('message', '')} {json.dumps(rec.get('trace', ''))}".lower()
                        if q_lower not in haystack:
                            continue
                    matches.append(rec)

        matches.sort(key=lambda r: r.get("ts", ""))
        truncated = len(matches) > limit
        matches = matches[:limit]

        summary = (
            f"Found {len(matches)} log entries for component='{component}' "
            f"(query='{query}', level={level or 'ANY'})."
        )
        return (
            f"logs:{component}",
            summary,
            {
                "component": component,
                "query": query,
                "level": lvl_upper,
                "count": len(matches),
                "truncated": truncated,
                "entries": matches,
            },
        )

    def _tool_get_lineage(
        self,
        node: str,
        direction: str = "upstream",
        depth: int = 5,
    ) -> tuple[str, str, dict[str, Any]]:
        dir_norm = direction.lower().strip()
        if dir_norm not in {"upstream", "downstream", "both"}:
            raise ValueError("direction must be 'upstream', 'downstream', or 'both'.")
        depth = max(1, min(int(depth), 10))

        _, edge_rows = self._execute_select_with_timeout(
            "SELECT upstream, downstream FROM lineage_edges"
        )
        up_adj: dict[str, list[str]] = {}
        down_adj: dict[str, list[str]] = {}
        for r in edge_rows:
            u, d = r["upstream"], r["downstream"]
            down_adj.setdefault(u, []).append(d)
            up_adj.setdefault(d, []).append(u)

        def _bfs(adj: dict[str, list[str]]) -> tuple[list[str], list[tuple[str, str]]]:
            visited = {node}
            ordered: list[str] = []
            edges_seen: list[tuple[str, str]] = []
            q: deque[tuple[str, int]] = deque([(node, 0)])
            while q:
                cur, d = q.popleft()
                if d >= depth:
                    continue
                for nxt in adj.get(cur, []):
                    edges_seen.append((cur, nxt))
                    if nxt not in visited:
                        visited.add(nxt)
                        ordered.append(nxt)
                        q.append((nxt, d + 1))
            return ordered, edges_seen

        upstream_nodes, up_edges = (
            _bfs(up_adj) if dir_norm in {"upstream", "both"} else ([], [])
        )
        downstream_nodes, down_edges = (
            _bfs(down_adj) if dir_norm in {"downstream", "both"} else ([], [])
        )

        data = {
            "node": node,
            "direction": dir_norm,
            "depth": depth,
            "upstream_nodes": upstream_nodes,
            "downstream_nodes": downstream_nodes,
            "edges": (
                [{"upstream": nxt, "downstream": cur} for cur, nxt in up_edges]
                + [{"upstream": cur, "downstream": nxt} for cur, nxt in down_edges]
            ),
        }
        summary = (
            f"Lineage for {node} ({dir_norm}, depth={depth}): "
            f"upstream={upstream_nodes}, downstream={downstream_nodes}."
        )
        return f"lineage:{node}", summary, data

    def _tool_list_changes(
        self,
        start: str,
        end: str,
        component: str | None = None,
    ) -> tuple[str, str, dict[str, Any]]:
        if component:
            _, rows = self._execute_select_with_timeout(
                """
                SELECT ts, type, component, author, description, version
                FROM change_events
                WHERE ts >= ? AND ts <= ? AND component = ?
                ORDER BY ts ASC
                LIMIT 200
                """,
                (start, end, component),
            )
        else:
            _, rows = self._execute_select_with_timeout(
                """
                SELECT ts, type, component, author, description, version
                FROM change_events
                WHERE ts >= ? AND ts <= ?
                ORDER BY ts ASC
                LIMIT 200
                """,
                (start, end),
            )
        summary = (
            f"Found {len(rows)} change_events in [{start}, {end}]"
            + (f" for component={component}." if component else ".")
        )
        return (
            f"change_events:{component or 'all'}",
            summary,
            {"start": start, "end": end, "component": component, "count": len(rows), "events": rows},
        )

    def _tool_get_schema_history(
        self,
        table: str,
        start: str,
        end: str,
    ) -> tuple[str, str, dict[str, Any]]:
        if table in ("*", "all", ""):
            _, rows = self._execute_select_with_timeout(
                """
                SELECT ts, "table" AS table_name, "column" AS column_name, change, old_type, new_type
                FROM schema_history
                WHERE ts >= ? AND ts <= ?
                ORDER BY ts ASC
                LIMIT 200
                """,
                (start, end),
            )
        else:
            _, rows = self._execute_select_with_timeout(
                """
                SELECT ts, "table" AS table_name, "column" AS column_name, change, old_type, new_type
                FROM schema_history
                WHERE "table" = ? AND ts >= ? AND ts <= ?
                ORDER BY ts ASC
                LIMIT 200
                """,
                (table, start, end),
            )
        summary = f"Found {len(rows)} schema_history events for table='{table}' in [{start}, {end}]."
        return (
            f"schema_history:{table}",
            summary,
            {"table": table, "start": start, "end": end, "count": len(rows), "changes": rows},
        )

    def _tool_get_job_runs(
        self,
        job: str,
        start: str,
        end: str,
    ) -> tuple[str, str, dict[str, Any]]:
        if job in ("*", "all", ""):
            _, rows = self._execute_select_with_timeout(
                """
                SELECT run_id, job, start, end, status, rows_in, rows_out
                FROM job_runs
                WHERE start >= ? AND start <= ?
                ORDER BY start ASC
                LIMIT 300
                """,
                (start, end),
            )
        else:
            _, rows = self._execute_select_with_timeout(
                """
                SELECT run_id, job, start, end, status, rows_in, rows_out
                FROM job_runs
                WHERE job = ? AND start >= ? AND start <= ?
                ORDER BY start ASC
                LIMIT 300
                """,
                (job, start, end),
            )
        enriched = []
        for r in rows:
            dur = (_parse_iso(r["end"]) - _parse_iso(r["start"])).total_seconds()
            ratio = round(r["rows_out"] / max(1, r["rows_in"]), 3)
            enriched.append({**r, "duration_sec": dur, "rows_out_in_ratio": ratio})
        failures = sum(1 for r in enriched if r["status"] != "SUCCESS")
        summary = f"Found {len(enriched)} job_runs for job='{job}' ({failures} failures) in [{start}, {end}]."
        return (
            f"job_runs:{job}",
            summary,
            {"job": job, "start": start, "end": end, "count": len(enriched), "failures": failures, "runs": enriched},
        )

    def _tool_run_select(self, sql: str) -> tuple[str, str, dict[str, Any]]:
        safe_sql = validate_and_limit_sql(sql)
        cols, rows = self._execute_select_with_timeout(safe_sql)
        summary = f"Executed validated SELECT returning {len(rows)} rows (cols={cols})."
        return (
            "sqlite:run_select",
            summary,
            {"executed_sql": safe_sql, "columns": cols, "row_count": len(rows), "rows": rows},
        )
