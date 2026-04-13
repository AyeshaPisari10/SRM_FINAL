"""
Compare two most recent stored snapshots for a supplier (drivers / scores delta).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from analytics import srm_store

logger = logging.getLogger(__name__)

_SCORE_KEYS = (
    "overall_risk_score",
    "performance_risk_score",
    "financial_risk_score",
    "geopolitical_risk_score",
    "dependency_risk_score",
)


def _parse_payload(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {}
    raw = row.get("payload_json")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.debug("risk_diff: bad payload_json")
    return {}


def _comp_delta(
    old: dict[str, Any],
    new: dict[str, Any],
    prefix: str,
) -> dict[str, Any]:
    keys = set(old.keys()) | set(new.keys())
    added = []
    removed = []
    changed = []
    for k in sorted(keys):
        o, n = old.get(k), new.get(k)
        if k not in old and k in new:
            added.append({"component": k, "new_value": n})
        elif k in old and k not in new:
            removed.append({"component": k, "old_value": o})
        elif o != n:
            changed.append({"component": k, "old_value": o, "new_value": n})
    return {"prefix": prefix, "added": added, "removed": removed, "changed": changed}


def supplier_risk_diff(srm_root: Path, supplier_id: str, *, limit_points: int = 30) -> dict[str, Any]:
    sid = str(supplier_id).strip()
    if not sid:
        return {"error": "supplier_id required"}
    rows = srm_store.list_snapshots(srm_root, supplier_id=sid, limit=max(2, min(int(limit_points), 500)))
    if len(rows) < 2:
        return {
            "supplier_id": sid,
            "points_available": len(rows),
            "error": "insufficient_snapshot_history",
            "hint": "Post snapshots or enable scheduled/overview snapshots to compare two points in time.",
        }
    newest, prev = rows[0], rows[1]
    pn = _parse_payload(newest)
    pp = _parse_payload(prev)
    if not pn:
        pn = dict(newest)
    if not pp:
        pp = dict(prev)

    score_delta: dict[str, dict[str, Any]] = {}
    for k in _SCORE_KEYS:
        o, n = pp.get(k), pn.get(k)
        if o is None and k == "overall_risk_score":
            o = pp.get("overall_score")
        if n is None and k == "overall_risk_score":
            n = pn.get("overall_score")
        if o is None and k == "performance_risk_score":
            o = pp.get("performance_score")
        if n is None and k == "performance_risk_score":
            n = pn.get("performance_score")
        if o is None and k == "financial_risk_score":
            o = pp.get("financial_score")
        if n is None and k == "financial_risk_score":
            n = pn.get("financial_score")
        if o is None and k == "geopolitical_risk_score":
            o = pp.get("geo_score")
        if n is None and k == "geopolitical_risk_score":
            n = pn.get("geo_score")
        if o is None and k == "dependency_risk_score":
            o = pp.get("dependency_score")
        if n is None and k == "dependency_risk_score":
            n = pn.get("dependency_score")
        try:
            fo = float(o) if o is not None else None
            fn = float(n) if n is not None else None
        except (TypeError, ValueError):
            fo, fn = None, None
        if fo is not None or fn is not None:
            score_delta[k] = {
                "previous": fo,
                "newest": fn,
                "delta": round((fn or 0) - (fo or 0), 4) if fo is not None and fn is not None else None,
            }

    perf_old = pp.get("perf_components") if isinstance(pp.get("perf_components"), dict) else {}
    perf_new = pn.get("perf_components") if isinstance(pn.get("perf_components"), dict) else {}
    dep_old = pp.get("dep_components") if isinstance(pp.get("dep_components"), dict) else {}
    dep_new = pn.get("dep_components") if isinstance(pn.get("dep_components"), dict) else {}

    perf_d = _comp_delta(perf_old, perf_new, "perf_components")
    dep_d = _comp_delta(dep_old, dep_new, "dep_components")

    lines: list[str] = []
    for sk, block in score_delta.items():
        d = block.get("delta")
        if d is not None and abs(float(d)) > 0.01:
            lines.append(f"{sk}: changed by {float(d):+.2f} vs previous snapshot.")

    def summarize(comp: dict[str, Any], label: str) -> None:
        for x in comp.get("added") or []:
            lines.append(f"{label}: new driver {x.get('component')} = {x.get('new_value')}")
        for x in comp.get("removed") or []:
            lines.append(f"{label}: driver {x.get('component')} dropped out of snapshot")
        for x in comp.get("changed") or []:
            lines.append(f"{label}: {x.get('component')} {x.get('old_value')} → {x.get('new_value')}")

    summarize(perf_d, "Operational")
    summarize(dep_d, "Dependency")

    return {
        "supplier_id": sid,
        "newest_captured_at": newest.get("captured_at"),
        "previous_captured_at": prev.get("captured_at"),
        "newest_source": newest.get("source"),
        "previous_source": prev.get("source"),
        "score_delta": score_delta,
        "operational_components": perf_d,
        "dependency_components": dep_d,
        "delta_summary_lines": lines[:25],
    }
