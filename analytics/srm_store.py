"""
SQLite persistence for risk snapshots, alerts, decisions, and AI run history.

DB path: $SRM_SQLITE_PATH or <srm_root>/srm_data/srm.sqlite
"""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_lock = threading.RLock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def db_path(srm_root: Path) -> Path:
    import os

    raw = os.environ.get("SRM_SQLITE_PATH", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    d = srm_root / "srm_data"
    d.mkdir(parents=True, exist_ok=True)
    return d / "srm.sqlite"


def init_db(srm_root: Path) -> Path:
    path = db_path(srm_root)
    with _lock:
        conn = sqlite3.connect(path, check_same_thread=False)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS risk_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    supplier_id TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    performance_score REAL,
                    financial_score REAL,
                    geo_score REAL,
                    dependency_score REAL,
                    overall_score REAL,
                    performance_level TEXT,
                    financial_level TEXT,
                    geo_level TEXT,
                    dependency_level TEXT,
                    overall_level TEXT,
                    payload_json TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_snapshots_supplier_time
                ON risk_snapshots (supplier_id, captured_at DESC);

                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    public_id TEXT NOT NULL UNIQUE,
                    supplier_id TEXT,
                    alert_type TEXT NOT NULL,
                    severity TEXT,
                    title TEXT NOT NULL,
                    body TEXT,
                    status TEXT NOT NULL DEFAULT 'open',
                    risk_context_json TEXT,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT,
                    assignee TEXT,
                    sla_due_at TEXT,
                    updated_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts (status, created_at DESC);

                CREATE TABLE IF NOT EXISTS alert_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_id INTEGER NOT NULL,
                    decision TEXT NOT NULL,
                    action_taken TEXT,
                    outcome TEXT,
                    decided_by TEXT,
                    decided_at TEXT NOT NULL,
                    FOREIGN KEY (alert_id) REFERENCES alerts(id)
                );

                CREATE TABLE IF NOT EXISTS ai_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    public_id TEXT NOT NULL UNIQUE,
                    supplier_id TEXT,
                    created_at TEXT NOT NULL,
                    context_json TEXT,
                    recommendation_json TEXT,
                    critic_json TEXT,
                    confidence_score REAL,
                    verdict TEXT,
                    correlation_id TEXT
                );

                CREATE TABLE IF NOT EXISTS rag_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    chunk_key TEXT NOT NULL,
                    body TEXT NOT NULL,
                    embedding BLOB NOT NULL,
                    dim INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(source, chunk_key)
                );

                CREATE INDEX IF NOT EXISTS idx_rag_source ON rag_chunks(source);
                CREATE INDEX IF NOT EXISTS idx_snapshots_captured ON risk_snapshots (captured_at DESC);

                CREATE TABLE IF NOT EXISTS alert_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_id INTEGER NOT NULL,
                    actor TEXT,
                    action TEXT NOT NULL,
                    detail_json TEXT,
                    correlation_id TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (alert_id) REFERENCES alerts(id)
                );
                CREATE INDEX IF NOT EXISTS idx_alert_audit_alert ON alert_audit_log (alert_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS tracked_alternate_selections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    focal_supplier_id TEXT NOT NULL,
                    alternate_supplier_id TEXT NOT NULL,
                    material_code TEXT NOT NULL DEFAULT '',
                    note TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(focal_supplier_id, alternate_supplier_id, material_code)
                );
                CREATE INDEX IF NOT EXISTS idx_tracked_alt_focal ON tracked_alternate_selections (focal_supplier_id);

                CREATE TABLE IF NOT EXISTS risk_snapshot_daily_rollup (
                    rollup_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    supplier_count INTEGER,
                    avg_overall REAL,
                    avg_performance REAL,
                    avg_financial REAL,
                    avg_geo REAL,
                    avg_dependency REAL,
                    batch_count INTEGER,
                    last_captured_at TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (rollup_date, source)
                );
                """
            )
            _apply_schema_migrations(conn)
            conn.commit()
        finally:
            conn.close()
    logger.info("SQLite ready at %s", path)
    return path


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    cur = conn.execute(f"PRAGMA table_info({table})")
    return {str(row[1]) for row in cur.fetchall()}


def _apply_schema_migrations(conn: sqlite3.Connection) -> None:
    cols = _table_columns(conn, "alerts")
    for name, stmt in (
        ("assignee", "ALTER TABLE alerts ADD COLUMN assignee TEXT"),
        ("sla_due_at", "ALTER TABLE alerts ADD COLUMN sla_due_at TEXT"),
        ("updated_at", "ALTER TABLE alerts ADD COLUMN updated_at TEXT"),
        ("correlation_id", "ALTER TABLE alerts ADD COLUMN correlation_id TEXT"),
    ):
        if name not in cols:
            conn.execute(stmt)
            cols.add(name)
    snap_cols = _table_columns(conn, "risk_snapshots")
    if "correlation_id" not in snap_cols:
        conn.execute("ALTER TABLE risk_snapshots ADD COLUMN correlation_id TEXT")
        snap_cols.add("correlation_id")
    if "snapshot_version" not in snap_cols:
        conn.execute("ALTER TABLE risk_snapshots ADD COLUMN snapshot_version TEXT")
    acols = _table_columns(conn, "ai_runs")
    if "correlation_id" not in acols:
        conn.execute("ALTER TABLE ai_runs ADD COLUMN correlation_id TEXT")
        acols.add("correlation_id")
    if "drivers_json" not in acols:
        conn.execute("ALTER TABLE ai_runs ADD COLUMN drivers_json TEXT")
        acols.add("drivers_json")
    if "ai_driver_summary" not in acols:
        conn.execute("ALTER TABLE ai_runs ADD COLUMN ai_driver_summary TEXT")
    cur = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracked_alternate_selections'"
    )
    if not cur.fetchone():
        conn.execute(
            """
            CREATE TABLE tracked_alternate_selections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                focal_supplier_id TEXT NOT NULL,
                alternate_supplier_id TEXT NOT NULL,
                material_code TEXT NOT NULL DEFAULT '',
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(focal_supplier_id, alternate_supplier_id, material_code)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tracked_alt_focal ON tracked_alternate_selections (focal_supplier_id)"
        )


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


ALLOWED_ALERT_STATUSES = frozenset({"open", "acknowledged", "assigned", "in_review", "closed"})


def append_alert_audit(
    srm_root: Path,
    alert_id: int,
    action: str,
    *,
    actor: str | None = None,
    detail: dict[str, Any] | None = None,
    correlation_id: str | None = None,
) -> None:
    path = db_path(srm_root)
    now = _utc_now()
    with _lock:
        conn = _connect(path)
        try:
            conn.execute(
                """
                INSERT INTO alert_audit_log (alert_id, actor, action, detail_json, correlation_id, created_at)
                VALUES (?,?,?,?,?,?)
                """,
                (
                    alert_id,
                    actor or "",
                    action,
                    json.dumps(detail or {}, default=str),
                    correlation_id or "",
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()


def insert_snapshots_from_rows(
    srm_root: Path,
    rows: list[dict[str, Any]],
    *,
    source: str = "overview_refresh",
    correlation_id: str | None = None,
    snapshot_version: str | None = None,
) -> tuple[int, str]:
    """Store one snapshot per supplier row (scores + levels). Returns (count, captured_at ISO)."""
    path = db_path(srm_root)
    captured = _utc_now()
    n = 0
    cid = (correlation_id or "").strip() or None
    sver = (snapshot_version or os.environ.get("SRM_SNAPSHOT_VERSION") or "1").strip()[:64] or "1"
    with _lock:
        conn = _connect(path)
        try:
            snap_cols = _table_columns(conn, "risk_snapshots")
            has_cid = "correlation_id" in snap_cols
            has_sver = "snapshot_version" in snap_cols
            for r in rows:
                sid = str(r.get("supplier_id", "")).strip()
                if not sid:
                    continue
                score_vals = (
                    r.get("performance_risk_score"),
                    r.get("financial_risk_score"),
                    r.get("geopolitical_risk_score"),
                    r.get("dependency_risk_score"),
                    r.get("overall_risk_score"),
                    r.get("performance_risk_level"),
                    r.get("financial_risk_level"),
                    r.get("geopolitical_risk_level"),
                    r.get("dependency_risk_level"),
                    r.get("overall_risk_level"),
                    json.dumps(r, default=str),
                )
                if has_cid and has_sver:
                    conn.execute(
                        """
                        INSERT INTO risk_snapshots (
                            supplier_id, captured_at, source, correlation_id, snapshot_version,
                            performance_score, financial_score, geo_score, dependency_score, overall_score,
                            performance_level, financial_level, geo_level, dependency_level, overall_level,
                            payload_json
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (sid, captured, source, cid, sver, *score_vals),
                    )
                elif has_cid:
                    conn.execute(
                        """
                        INSERT INTO risk_snapshots (
                            supplier_id, captured_at, source, correlation_id,
                            performance_score, financial_score, geo_score, dependency_score, overall_score,
                            performance_level, financial_level, geo_level, dependency_level, overall_level,
                            payload_json
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (sid, captured, source, cid, *score_vals),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO risk_snapshots (
                            supplier_id, captured_at, source,
                            performance_score, financial_score, geo_score, dependency_score, overall_score,
                            performance_level, financial_level, geo_level, dependency_level, overall_level,
                            payload_json
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (sid, captured, source, *score_vals),
                    )
                n += 1
            conn.commit()
        finally:
            conn.close()
    day = captured[:10] if len(captured) >= 10 else captured
    refresh_daily_rollup(srm_root, day, source)
    return n, captured


_ALERT_SEVERITIES_ALLOWED = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL", "INFO"})
_ALERT_TYPES_KNOWN = frozenset({"MANUAL", "AUTO"})


def list_alerts(
    srm_root: Path,
    status: str | None = None,
    limit: int = 100,
    *,
    severities: list[str] | None = None,
    exclude_alert_types: list[str] | None = None,
) -> list[dict[str, Any]]:
    path = db_path(srm_root)
    lim = max(1, min(int(limit), 50000))
    norm_sev: list[str] = []
    if severities:
        for s in severities:
            u = str(s).strip().upper()
            if u in _ALERT_SEVERITIES_ALLOWED:
                norm_sev.append(u)
    norm_ex_types: list[str] = []
    if exclude_alert_types:
        for t in exclude_alert_types:
            u = str(t).strip().upper()
            if u in _ALERT_TYPES_KNOWN:
                norm_ex_types.append(u)
    conds: list[str] = []
    params: list[Any] = []
    if status:
        conds.append("status = ?")
        params.append(status)
    if norm_sev:
        ph = ",".join("?" * len(norm_sev))
        conds.append(f"UPPER(COALESCE(TRIM(severity), '')) IN ({ph})")
        params.extend(norm_sev)
    if norm_ex_types:
        ph = ",".join("?" * len(norm_ex_types))
        conds.append(f"UPPER(COALESCE(TRIM(alert_type), '')) NOT IN ({ph})")
        params.extend(norm_ex_types)
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    params.append(lim)
    sql = f"SELECT * FROM alerts{where} ORDER BY created_at DESC LIMIT ?"
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
        finally:
            conn.close()


def list_recent_alerts_for_supplier(
    srm_root: Path,
    supplier_id: str,
    *,
    limit: int = 3,
    severities_high_only: bool = False,
) -> list[dict[str, Any]]:
    """Newest alerts for a supplier. If severities_high_only, only HIGH and CRITICAL."""
    path = db_path(srm_root)
    sid = str(supplier_id).strip()
    lim = max(1, min(int(limit), 50))
    if not sid:
        return []
    with _lock:
        conn = _connect(path)
        try:
            if severities_high_only:
                cur = conn.execute(
                    """
                    SELECT * FROM alerts
                    WHERE supplier_id = ?
                      AND UPPER(COALESCE(TRIM(severity), '')) IN ('HIGH', 'CRITICAL')
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (sid, lim),
                )
            else:
                cur = conn.execute(
                    """
                    SELECT * FROM alerts
                    WHERE supplier_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (sid, lim),
                )
            return [dict(row) for row in cur.fetchall()]
        finally:
            conn.close()


def record_tracked_alternate(
    srm_root: Path,
    focal_supplier_id: str,
    alternate_supplier_id: str,
    *,
    material_code: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """User-marked preferred alternate for a focal supplier (used in AI decision context)."""
    path = db_path(srm_root)
    focal = str(focal_supplier_id).strip()
    alt = str(alternate_supplier_id).strip()
    if not focal or not alt:
        raise ValueError("focal_supplier_id and alternate_supplier_id are required")
    mc = (material_code or "").strip()
    now = _utc_now()
    with _lock:
        conn = _connect(path)
        try:
            conn.execute(
                """
                INSERT INTO tracked_alternate_selections
                (focal_supplier_id, alternate_supplier_id, material_code, note, created_at, updated_at)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(focal_supplier_id, alternate_supplier_id, material_code)
                DO UPDATE SET note=excluded.note, updated_at=excluded.updated_at
                """,
                (focal, alt, mc, (note or "").strip(), now, now),
            )
            conn.commit()
        finally:
            conn.close()
    return {"ok": True, "focal_supplier_id": focal, "alternate_supplier_id": alt, "material_code": mc}


def list_tracked_alternates_for_focal(
    srm_root: Path,
    focal_supplier_id: str,
    *,
    limit: int = 25,
) -> list[dict[str, Any]]:
    path = db_path(srm_root)
    focal = str(focal_supplier_id).strip()
    if not focal:
        return []
    lim = max(1, min(int(limit), 100))
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                """
                SELECT * FROM tracked_alternate_selections
                WHERE focal_supplier_id = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (focal, lim),
            )
            return [dict(row) for row in cur.fetchall()]
        finally:
            conn.close()


def preferred_alternate_ids_for_focal(
    srm_root: Path,
    focal_supplier_id: str,
    *,
    limit: int = 50,
) -> frozenset[str]:
    """
    Alternate supplier IDs the user saved for this focal (tracked_alternate_selections).
    Used to bump ranking toward previously accepted / pinned alternates.
    """
    rows = list_tracked_alternates_for_focal(srm_root, focal_supplier_id, limit=limit)
    out: set[str] = set()
    for r in rows:
        aid = str(r.get("alternate_supplier_id") or "").strip()
        if aid:
            out.add(aid)
    return frozenset(out)


def create_alert(
    srm_root: Path,
    *,
    supplier_id: str | None,
    alert_type: str,
    title: str,
    body: str | None = None,
    severity: str | None = "medium",
    risk_context: dict | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    path = db_path(srm_root)
    public_id = str(uuid.uuid4())
    now = _utc_now()
    ctx = json.dumps(risk_context or {}, default=str)
    cid = (correlation_id or "").strip() or None
    with _lock:
        conn = _connect(path)
        try:
            acols = _table_columns(conn, "alerts")
            if "correlation_id" in acols:
                cur = conn.execute(
                    """
                    INSERT INTO alerts (public_id, supplier_id, alert_type, severity, title, body, status, risk_context_json, created_at, updated_at, correlation_id)
                    VALUES (?,?,?,?,?,?, 'open', ?, ?, ?, ?)
                    """,
                    (public_id, supplier_id, alert_type.upper(), severity, title, body or "", ctx, now, now, cid),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO alerts (public_id, supplier_id, alert_type, severity, title, body, status, risk_context_json, created_at, updated_at)
                    VALUES (?,?,?,?,?,?, 'open', ?, ?, ?)
                    """,
                    (public_id, supplier_id, alert_type.upper(), severity, title, body or "", ctx, now, now),
                )
            rid = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
    return {"id": rid, "public_id": public_id, "created_at": now}


def add_decision(
    srm_root: Path,
    *,
    alert_id: int,
    decision: str,
    action_taken: str | None = None,
    outcome: str | None = None,
    decided_by: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Record decision, close alert. Returns {id, decided_at} for the new decision row."""
    path = db_path(srm_root)
    now = _utc_now()
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                """
                INSERT INTO alert_decisions (alert_id, decision, action_taken, outcome, decided_by, decided_at)
                VALUES (?,?,?,?,?,?)
                """,
                (alert_id, decision, action_taken or "", outcome or "", decided_by or "", now),
            )
            rid = cur.lastrowid
            conn.execute(
                "UPDATE alerts SET status = 'closed', resolved_at = ?, updated_at = ? WHERE id = ?",
                (now, now, alert_id),
            )
            conn.commit()
        finally:
            conn.close()
    append_alert_audit(
        srm_root,
        alert_id,
        "decision_recorded",
        actor=decided_by,
        detail={"decision": decision, "decision_row_id": int(rid)},
        correlation_id=correlation_id,
    )
    return {"id": int(rid), "decided_at": now}


def update_alert_status(srm_root: Path, alert_id: int, status: str) -> bool:
    """Backward-compatible: sets status + updated_at (no audit row). Prefer patch_alert."""
    path = db_path(srm_root)
    now = _utc_now()
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                "UPDATE alerts SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, alert_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def patch_alert(
    srm_root: Path,
    alert_id: int,
    *,
    status: str | None = None,
    assignee: str | None = None,
    sla_due_at: str | None = None,
    actor: str | None = None,
    correlation_id: str | None = None,
) -> bool:
    """Update workflow fields with audit trail. Omitted fields unchanged. Use None to clear assignee/sla."""
    path = db_path(srm_root)
    now = _utc_now()
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,))
            row = cur.fetchone()
            if not row:
                return False
            before = dict(row)
            sets: list[str] = []
            params: list[Any] = []
            if status is not None:
                st = status.strip().lower()
                if st not in ALLOWED_ALERT_STATUSES:
                    raise ValueError(f"invalid status: {status}")
                if (before.get("status") or "") != st:
                    append_alert_audit(
                        srm_root,
                        alert_id,
                        "status_changed",
                        actor=actor,
                        detail={"before": before.get("status"), "after": st},
                        correlation_id=correlation_id,
                    )
                sets.append("status = ?")
                params.append(st)
            if assignee is not None:
                av = (assignee or "").strip()
                if (before.get("assignee") or "") != av:
                    append_alert_audit(
                        srm_root,
                        alert_id,
                        "assignee_changed",
                        actor=actor,
                        detail={"before": before.get("assignee"), "after": av},
                        correlation_id=correlation_id,
                    )
                sets.append("assignee = ?")
                params.append(av or None)
            if sla_due_at is not None:
                sv = (sla_due_at or "").strip()
                if (before.get("sla_due_at") or "") != sv:
                    append_alert_audit(
                        srm_root,
                        alert_id,
                        "sla_changed",
                        actor=actor,
                        detail={"before": before.get("sla_due_at"), "after": sv},
                        correlation_id=correlation_id,
                    )
                sets.append("sla_due_at = ?")
                params.append(sv or None)
            if not sets:
                return True
            sets.append("updated_at = ?")
            params.append(now)
            params.append(alert_id)
            sql = f"UPDATE alerts SET {', '.join(sets)} WHERE id = ?"
            conn.execute(sql, params)
            conn.commit()
            return True
        finally:
            conn.close()


def list_alert_audit_log(srm_root: Path, alert_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
    path = db_path(srm_root)
    lim = max(1, min(int(limit), 500))
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                "SELECT * FROM alert_audit_log WHERE alert_id = ? ORDER BY id DESC LIMIT ?",
                (alert_id, lim),
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()


def refresh_daily_rollup(srm_root: Path, rollup_date: str, source: str) -> None:
    """Recompute one (day, source) row from risk_snapshots."""
    path = db_path(srm_root)
    day = (rollup_date or "")[:10]
    if len(day) < 10:
        return
    now = _utc_now()
    with _lock:
        conn = _connect(path)
        try:
            conn.execute(
                "DELETE FROM risk_snapshot_daily_rollup WHERE rollup_date = ? AND source = ?",
                (day, source),
            )
            conn.execute(
                """
                INSERT INTO risk_snapshot_daily_rollup (
                    rollup_date, source, supplier_count, avg_overall, avg_performance,
                    avg_financial, avg_geo, avg_dependency, batch_count, last_captured_at, updated_at
                )
                SELECT
                    substr(captured_at, 1, 10),
                    source,
                    COUNT(*),
                    AVG(overall_score),
                    AVG(performance_score),
                    AVG(financial_score),
                    AVG(geo_score),
                    AVG(dependency_score),
                    COUNT(DISTINCT captured_at),
                    MAX(captured_at),
                    ?
                FROM risk_snapshots
                WHERE substr(captured_at, 1, 10) = ? AND source = ?
                GROUP BY substr(captured_at, 1, 10), source
                """,
                (now, day, source),
            )
            conn.commit()
        finally:
            conn.close()


def list_daily_rollups(srm_root: Path, *, limit: int = 365) -> list[dict[str, Any]]:
    path = db_path(srm_root)
    lim = max(1, min(int(limit), 2000))
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                """
                SELECT * FROM risk_snapshot_daily_rollup
                ORDER BY rollup_date DESC, source
                LIMIT ?
                """,
                (lim,),
            )
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                for k in ("avg_overall", "avg_performance", "avg_financial", "avg_geo", "avg_dependency"):
                    if r.get(k) is not None:
                        r[k] = round(float(r[k]), 4)
            return rows
        finally:
            conn.close()


def insert_ai_run(
    srm_root: Path,
    *,
    supplier_id: str | None,
    context: dict,
    recommendation: dict,
    critic: dict | None,
    confidence: float | None,
    verdict: str | None,
    correlation_id: str | None = None,
    drivers_json: list[dict[str, Any]] | None = None,
    ai_driver_summary: str | None = None,
) -> dict[str, Any]:
    path = db_path(srm_root)
    public_id = str(uuid.uuid4())
    now = _utc_now()
    drivers_blob = json.dumps(drivers_json or [], default=str)
    summary_blob = (ai_driver_summary or "").strip()[:8000]
    with _lock:
        conn = _connect(path)
        try:
            rcols = _table_columns(conn, "ai_runs")
            if "drivers_json" in rcols and "ai_driver_summary" in rcols:
                cur = conn.execute(
                    """
                    INSERT INTO ai_runs (
                        public_id, supplier_id, created_at, context_json, recommendation_json, critic_json,
                        confidence_score, verdict, correlation_id, drivers_json, ai_driver_summary
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        public_id,
                        supplier_id,
                        now,
                        json.dumps(context, default=str),
                        json.dumps(recommendation, default=str),
                        json.dumps(critic or {}, default=str),
                        confidence,
                        verdict,
                        correlation_id or "",
                        drivers_blob,
                        summary_blob,
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO ai_runs (
                        public_id, supplier_id, created_at, context_json, recommendation_json, critic_json, confidence_score, verdict, correlation_id
                    ) VALUES (?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        public_id,
                        supplier_id,
                        now,
                        json.dumps(context, default=str),
                        json.dumps(recommendation, default=str),
                        json.dumps(critic or {}, default=str),
                        confidence,
                        verdict,
                        correlation_id or "",
                    ),
                )
            rid = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
    return {"id": rid, "public_id": public_id, "created_at": now}


def has_open_auto_alert_for_rule(srm_root: Path, supplier_id: str, rule_id: str) -> bool:
    """True if an open AUTO alert already exists for this supplier and rule (JSON context match)."""
    path = db_path(srm_root)
    frag_compact = f'"rule_id":"{rule_id}"'
    frag_pretty = f'"rule_id": "{rule_id}"'
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                """
                SELECT 1 FROM alerts
                WHERE supplier_id = ? AND status = 'open' AND alert_type = 'AUTO'
                  AND (risk_context_json LIKE ? OR risk_context_json LIKE ?)
                LIMIT 1
                """,
                (supplier_id, f"%{frag_compact}%", f"%{frag_pretty}%"),
            )
            return cur.fetchone() is not None
        finally:
            conn.close()


def list_ai_runs(srm_root: Path, supplier_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    path = db_path(srm_root)
    with _lock:
        conn = _connect(path)
        try:
            if supplier_id:
                cur = conn.execute(
                    "SELECT * FROM ai_runs WHERE supplier_id = ? ORDER BY created_at DESC LIMIT ?",
                    (supplier_id, limit),
                )
            else:
                cur = conn.execute("SELECT * FROM ai_runs ORDER BY created_at DESC LIMIT ?", (limit,))
            return [dict(row) for row in cur.fetchall()]
        finally:
            conn.close()


def get_ai_run(srm_root: Path, run_id: int) -> dict[str, Any] | None:
    path = db_path(srm_root)
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute("SELECT * FROM ai_runs WHERE id = ?", (int(run_id),))
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_alert(srm_root: Path, alert_id: int) -> dict[str, Any] | None:
    path = db_path(srm_root)
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,))
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def list_alert_decisions(srm_root: Path, alert_id: int) -> list[dict[str, Any]]:
    path = db_path(srm_root)
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                "SELECT * FROM alert_decisions WHERE alert_id = ? ORDER BY decided_at DESC",
                (alert_id,),
            )
            return [dict(row) for row in cur.fetchall()]
        finally:
            conn.close()


def list_snapshots(
    srm_root: Path,
    *,
    supplier_id: str | None = None,
    source: str | None = None,
    captured_after: str | None = None,
    captured_before: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Return snapshot rows newest-first (bounded). ISO date strings for after/before compare lexicographically."""
    path = db_path(srm_root)
    lim = max(1, min(int(limit), 5000))
    clauses: list[str] = []
    params: list[Any] = []
    if supplier_id:
        clauses.append("supplier_id = ?")
        params.append(str(supplier_id).strip())
    if source:
        clauses.append("source = ?")
        params.append(source)
    if captured_after:
        clauses.append("captured_at >= ?")
        params.append(captured_after)
    if captured_before:
        clauses.append("captured_at <= ?")
        params.append(captured_before)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(lim)
    sql = f"SELECT * FROM risk_snapshots{where} ORDER BY captured_at DESC LIMIT ?"
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
        finally:
            conn.close()


def supplier_snapshot_trend_metrics(
    srm_root: Path,
    supplier_id: str,
    *,
    limit_points: int = 30,
) -> dict[str, Any]:
    """
    Compare two most recent snapshot rows for one supplier (newest vs previous).
    Returns risk_change (delta overall), trend_direction, and optional per-pillar deltas.
    """
    sid = str(supplier_id).strip()
    if not sid:
        return {"error": "supplier_id required"}
    rows = list_snapshots(srm_root, supplier_id=sid, limit=max(2, min(int(limit_points), 500)))
    if len(rows) < 2:
        return {
            "supplier_id": sid,
            "points_available": len(rows),
            "risk_change": None,
            "trend_direction": "insufficient_data",
            "trend_arrow": "",
        }
    newest, prev = rows[0], rows[1]

    def fnum(r: dict, k: str) -> float | None:
        v = r.get(k)
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    o_new = fnum(newest, "overall_score")
    o_prev = fnum(prev, "overall_score")
    risk_change = None
    trend_direction = "flat"
    if o_new is not None and o_prev is not None:
        risk_change = round(o_new - o_prev, 4)
        if risk_change > 0.5:
            trend_direction = "worsening"
        elif risk_change < -0.5:
            trend_direction = "improving"
        else:
            trend_direction = "stable"
    trend_arrow = ""
    if trend_direction == "worsening":
        trend_arrow = "↑"
    elif trend_direction == "improving":
        trend_arrow = "↓"
    elif trend_direction == "stable":
        trend_arrow = "→"

    pillars = ("performance_score", "financial_score", "geo_score", "dependency_score")
    pillar_delta: dict[str, float | None] = {}
    for p in pillars:
        a, b = fnum(newest, p), fnum(prev, p)
        pillar_delta[p] = round(a - b, 4) if a is not None and b is not None else None

    return {
        "supplier_id": sid,
        "newest_captured_at": newest.get("captured_at"),
        "previous_captured_at": prev.get("captured_at"),
        "newest_source": newest.get("source"),
        "previous_source": prev.get("source"),
        "risk_change": risk_change,
        "trend_direction": trend_direction,
        "trend_arrow": trend_arrow,
        "overall_newest": o_new,
        "overall_previous": o_prev,
        "pillar_delta": pillar_delta,
        "points_available": len(rows),
    }


def snapshot_kpi_trend(
    srm_root: Path,
    *,
    component_group: str,
    kpi_keys: list[str],
    limit_batches: int = 30,
) -> list[dict[str, Any]]:
    """
    Extract sub-KPI averages per batch from payload_json.
    Returns [{captured_at, supplier_count, kpi1_avg, kpi2_avg, ...}, ...]
    """
    path = db_path(srm_root)
    cap = max(1, min(int(limit_batches), 100))
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                "SELECT DISTINCT captured_at FROM risk_snapshots ORDER BY captured_at DESC LIMIT ?",
                (cap,),
            )
            batch_times = [row["captured_at"] for row in cur.fetchall()]
            if not batch_times:
                return []

            results = []
            for bt in batch_times:
                cur2 = conn.execute(
                    "SELECT payload_json FROM risk_snapshots WHERE captured_at = ?",
                    (bt,),
                )
                sums: dict[str, float] = {k: 0.0 for k in kpi_keys}
                counts: dict[str, int] = {k: 0 for k in kpi_keys}
                n = 0
                for snap_row in cur2:
                    pj = snap_row["payload_json"]
                    if not pj:
                        continue
                    try:
                        payload = json.loads(pj)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    comp = payload.get(component_group)
                    if not isinstance(comp, dict):
                        continue
                    n += 1
                    for k in kpi_keys:
                        v = comp.get(k)
                        if v is not None:
                            try:
                                fv = float(v)
                                if not (isinstance(fv, float) and math.isnan(fv)):
                                    sums[k] += fv
                                    counts[k] += 1
                            except (TypeError, ValueError):
                                pass
                entry: dict[str, Any] = {"captured_at": bt, "supplier_count": n}
                for k in kpi_keys:
                    if counts[k] > 0:
                        entry[f"avg_{k}"] = round(sums[k] / counts[k], 4)
                    else:
                        entry[f"avg_{k}"] = None
                results.append(entry)
            return results
        finally:
            conn.close()


def snapshot_portfolio_trend(
    srm_root: Path,
    *,
    limit_points: int = 120,
) -> list[dict[str, Any]]:
    """
    One aggregate per distinct captured_at (each refresh/snapshot job writes the same timestamp for all suppliers).
    """
    path = db_path(srm_root)
    cap = max(1, min(int(limit_points), 500))
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                """
                SELECT
                    captured_at,
                    source,
                    COUNT(*) AS supplier_count,
                    AVG(overall_score) AS avg_overall,
                    AVG(performance_score) AS avg_performance,
                    AVG(financial_score) AS avg_financial,
                    AVG(geo_score) AS avg_geo,
                    AVG(dependency_score) AS avg_dependency
                FROM risk_snapshots
                GROUP BY captured_at, source
                ORDER BY captured_at DESC
                LIMIT ?
                """,
                (cap,),
            )
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:
                for k in ("avg_overall", "avg_performance", "avg_financial", "avg_geo", "avg_dependency"):
                    if r.get(k) is not None:
                        r[k] = round(float(r[k]), 4)
            return rows
        finally:
            conn.close()


def _cohort_rank_counts(scores: list[float], *, critical_n: int, high_n: int) -> dict[str, int]:
    """Match dashboard cohort policy: top critical_n scores → CRITICAL, next high_n → HIGH, rest split LOW/MEDIUM."""
    vals = sorted(
        (float(s) for s in scores if s is not None and not (isinstance(s, float) and math.isnan(s))),
        reverse=True,
    )
    n = len(vals)
    if n == 0:
        return {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    cn = min(max(0, critical_n), n)
    hn = min(max(0, high_n), max(0, n - cn))
    rest = n - cn - hn
    low_c = rest // 2
    med_c = rest - low_c
    return {"CRITICAL": cn, "HIGH": hn, "MEDIUM": med_c, "LOW": low_c}


def cohort_snapshot_trend_batches(
    srm_root: Path,
    supplier_ids: list[str],
    *,
    critical_n: int = 5,
    high_n: int = 5,
    limit_batches: int = 8,
) -> list[dict[str, Any]]:
    """
    For the last N snapshot batches, cohort metrics restricted to supplier_ids (same rank policy as UI).
    """
    ids = [str(x).strip() for x in supplier_ids if str(x).strip()]
    if not ids:
        return []
    path = db_path(srm_root)
    cap = max(1, min(int(limit_batches), 120))
    ph = ",".join("?" * len(ids))
    out: list[dict[str, Any]] = []
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute(
                f"""
                SELECT DISTINCT captured_at
                FROM risk_snapshots
                WHERE supplier_id IN ({ph})
                ORDER BY captured_at DESC
                LIMIT ?
                """,
                (*ids, cap),
            )
            batches = [str(r[0]) for r in cur.fetchall() if r[0]]
            for captured_at in batches:
                cur2 = conn.execute(
                    f"""
                    SELECT overall_score
                    FROM risk_snapshots
                    WHERE captured_at = ? AND supplier_id IN ({ph}) AND overall_score IS NOT NULL
                    """,
                    (captured_at, *ids),
                )
                scores = [float(r[0]) for r in cur2.fetchall()]
                dist = _cohort_rank_counts(scores, critical_n=critical_n, high_n=high_n)
                avg_ov = round(sum(scores) / len(scores), 4) if scores else None
                out.append(
                    {
                        "captured_at": captured_at,
                        "supplier_count": len(scores),
                        "avg_overall": avg_ov,
                        "cohort_rank_distribution": dist,
                    }
                )
        finally:
            conn.close()
    return out


def alert_statistics(srm_root: Path) -> dict[str, Any]:
    path = db_path(srm_root)
    with _lock:
        conn = _connect(path)
        try:
            by_status: dict[str, int] = {}
            cur = conn.execute("SELECT status, COUNT(*) AS n FROM alerts GROUP BY status")
            for row in cur.fetchall():
                by_status[str(row["status"])] = int(row["n"])
            by_type: dict[str, int] = {}
            cur = conn.execute("SELECT alert_type, COUNT(*) AS n FROM alerts GROUP BY alert_type")
            for row in cur.fetchall():
                by_type[str(row["alert_type"])] = int(row["n"])
            cur = conn.execute("SELECT COUNT(*) AS n FROM alerts")
            total = int(cur.fetchone()["n"])
            cur = conn.execute(
                "SELECT COUNT(*) AS n FROM alerts "
                "WHERE LOWER(TRIM(COALESCE(status, ''))) = 'open' "
                "AND UPPER(TRIM(COALESCE(severity, ''))) = 'CRITICAL'"
            )
            open_critical_count = int(cur.fetchone()["n"])
            return {
                "total": total,
                "by_status": by_status,
                "by_type": by_type,
                "open_critical_count": open_critical_count,
            }
        finally:
            conn.close()
