"""
Optional second database for analytics / BI (warehouse mirror).

Set SRM_WAREHOUSE_DATABASE_URL, e.g.:
  sqlite:////absolute/path/to/warehouse.sqlite
  postgresql+psycopg://user:pass@host:5432/srm_wh

Requires: pip install sqlalchemy (+ psycopg for PostgreSQL URLs).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_engine = None

_META = None
_SNAP_TABLE = None
_DEC_TABLE = None


def warehouse_url() -> str:
    return os.environ.get("SRM_WAREHOUSE_DATABASE_URL", "").strip()


def _get_engine():
    global _engine
    if not warehouse_url():
        return None
    if _engine is not None:
        return _engine
    try:
        from sqlalchemy import create_engine
    except ImportError:
        logger.warning("sqlalchemy not installed; warehouse mirror disabled")
        return None
    try:
        _engine = create_engine(warehouse_url(), pool_pre_ping=True, future=True)
    except Exception:
        logger.exception("warehouse create_engine failed")
        return None
    return _engine


def _tables():
    global _META, _SNAP_TABLE, _DEC_TABLE
    if _META is not None:
        return _META, _SNAP_TABLE, _DEC_TABLE
    from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Text

    md = MetaData()
    snap = Table(
        "srm_wh_risk_snapshots",
        md,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("supplier_id", String(128), nullable=False),
        Column("captured_at", String(64), nullable=False),
        Column("source", String(128), nullable=False),
        Column("performance_score", Float),
        Column("financial_score", Float),
        Column("geo_score", Float),
        Column("dependency_score", Float),
        Column("overall_score", Float),
        Column("performance_level", String(32)),
        Column("financial_level", String(32)),
        Column("geo_level", String(32)),
        Column("dependency_level", String(32)),
        Column("overall_level", String(32)),
    )
    dec = Table(
        "srm_wh_alert_decisions",
        md,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("sqlite_alert_id", Integer, nullable=False),
        Column("sqlite_decision_id", Integer, nullable=False),
        Column("public_id", String(64)),
        Column("decided_at", String(64)),
        Column("decision", String(32)),
        Column("supplier_id", String(128)),
        Column("alert_type", String(32)),
        Column("summary_text", Text),
    )
    _META, _SNAP_TABLE, _DEC_TABLE = md, snap, dec
    return md, snap, dec


def maybe_mirror_snapshots(
    _srm_root: Path,
    rows: list[dict[str, Any]],
    captured_at: str,
    source: str,
) -> dict[str, Any]:
    """Append snapshot rows to warehouse (no dedupe — time-series fact table)."""
    engine = _get_engine()
    if not engine:
        return {"skipped": True, "reason": "warehouse not configured or sqlalchemy missing"}
    md, snap, _ = _tables()
    md.create_all(engine, checkfirst=True)
    from sqlalchemy import insert

    n = 0
    try:
        with engine.begin() as conn:
            for r in rows:
                sid = str(r.get("supplier_id", "")).strip()
                if not sid:
                    continue
                conn.execute(
                    insert(snap).values(
                        supplier_id=sid,
                        captured_at=captured_at,
                        source=source[:128],
                        performance_score=r.get("performance_risk_score"),
                        financial_score=r.get("financial_risk_score"),
                        geo_score=r.get("geopolitical_risk_score"),
                        dependency_score=r.get("dependency_risk_score"),
                        overall_score=r.get("overall_risk_score"),
                        performance_level=(r.get("performance_risk_level") or "")[:32] or None,
                        financial_level=(r.get("financial_risk_level") or "")[:32] or None,
                        geo_level=(r.get("geopolitical_risk_level") or "")[:32] or None,
                        dependency_level=(r.get("dependency_risk_level") or "")[:32] or None,
                        overall_level=(r.get("overall_risk_level") or "")[:32] or None,
                    )
                )
                n += 1
    except Exception:
        logger.exception("warehouse mirror_snapshots failed")
        return {"error": "mirror_failed", "mirrored": 0}
    return {"mirrored": n, "captured_at": captured_at, "source": source}


def maybe_mirror_alert_decision(
    _srm_root: Path,
    *,
    alert_id: int,
    decision_id: int,
    public_id: str,
    decided_at: str,
    decision: str,
    supplier_id: str | None,
    alert_type: str,
    summary_text: str,
) -> dict[str, Any]:
    engine = _get_engine()
    if not engine:
        return {"skipped": True, "reason": "warehouse not configured or sqlalchemy missing"}
    md, _, dec = _tables()
    md.create_all(engine, checkfirst=True)
    from sqlalchemy import insert

    try:
        with engine.begin() as conn:
            conn.execute(
                insert(dec).values(
                    sqlite_alert_id=alert_id,
                    sqlite_decision_id=decision_id,
                    public_id=(public_id or "")[:64] or None,
                    decided_at=decided_at,
                    decision=decision[:32],
                    supplier_id=(supplier_id or "")[:128] or None,
                    alert_type=(alert_type or "")[:32] or None,
                    summary_text=summary_text[:8000],
                )
            )
    except Exception:
        logger.exception("warehouse mirror_alert_decision failed")
        return {"error": "mirror_failed"}
    return {"mirrored": True}
