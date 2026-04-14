"""
AUTO alerts from overview rows using numeric rules (safe_eval) + SQLite deduplication.
"""

from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
from typing import Any

from analytics.safe_eval import SafeEvalError, eval_expression
from analytics import events_outbound, srm_store
from analytics.geopolitical_risk import GEO_RISK_LEVELS
from analytics.logging_context import get_correlation_id

logger = logging.getLogger(__name__)

_CONFIG_NAME = "auto_alert_rules.json"
_PO_ANALYTICS_RULES = Path("analytics") / "config" / "po_analytics_rules.json"
_FIN_PROXY_MAP = Path("analytics") / "config" / "financial_proxy_map.json"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            out = json.load(f)
        return out if isinstance(out, dict) else {}
    except Exception:
        return {}


def _critical_min_from_risk_levels(cfg: dict[str, Any], path: list[str], default: float) -> float:
    try:
        cur: Any = cfg
        for k in path:
            cur = cur[k]
        return float(cur["CRITICAL"]["min"])
    except Exception:
        return default


def _synced_critical_thresholds(srm_root: Path) -> dict[str, float]:
    """
    Lower bounds of CRITICAL bands, aligned with scoring configs / UI level logic.
    Keys match safe_eval variables in _row_vars (geo = geopolitical score).
    """
    po = _read_json(srm_root / _PO_ANALYTICS_RULES)
    fin = _read_json(srm_root / _FIN_PROXY_MAP)
    return {
        "overall": _critical_min_from_risk_levels(po, ["overall_risk", "risk_levels"], 28.0),
        "performance": _critical_min_from_risk_levels(po, ["performance_score", "risk_levels"], 36.0),
        "dependency": _critical_min_from_risk_levels(po, ["dependency_risk", "risk_levels"], 32.0),
        "financial": _critical_min_from_risk_levels(fin, ["risk_levels"], 65.0),
        "geo": float(GEO_RISK_LEVELS["CRITICAL"]["min"]),
    }


def _sync_pillar_to_var(pillar: str) -> str | None:
    p = pillar.strip().lower()
    if p in ("geopolitical", "geopolitics"):
        p = "geo"
    aliases = {
        "overall": "overall",
        "performance": "performance",
        "operational": "performance",
        "financial": "financial",
        "dependency": "dependency",
        "geo": "geo",
    }
    return aliases.get(p)


def _resolve_rule_expr(rule: dict[str, Any], thresholds: dict[str, float]) -> tuple[str | None, str | None]:
    """
    Returns (expression, required_var) where required_var must be present in vars_ for sync rules.
    """
    expr = str(rule.get("condition_expr") or "").strip()
    sync_raw = rule.get("sync_critical_threshold")
    if sync_raw is None and rule.get("sync_overall_critical_threshold"):
        sync_raw = "overall"
    if isinstance(sync_raw, str) and sync_raw.strip():
        var = _sync_pillar_to_var(sync_raw)
        if var and var in thresholds:
            return f"{var} >= {thresholds[var]}", var
    if expr:
        return expr, None
    return None, None


def _config_path(srm_root: Path) -> Path:
    return srm_root / "analytics" / "config" / _CONFIG_NAME


def load_rules(srm_root: Path) -> dict[str, Any]:
    p = _config_path(srm_root)
    if not p.exists():
        return {"enabled": False, "rules": []}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _row_vars(row: dict[str, Any]) -> dict[str, float] | None:
    """Map overview supplier row to safe_eval variables."""
    mapping = {
        "overall": "overall_risk_score",
        "performance": "performance_risk_score",
        "financial": "financial_risk_score",
        "geo": "geopolitical_risk_score",
        "dependency": "dependency_risk_score",
    }
    out: dict[str, float] = {}
    for short, key in mapping.items():
        v = row.get(key)
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if math.isnan(fv):
            continue
        out[short] = fv
    if "overall" not in out:
        return None
    return out


def _row_vars_for_auto_alert(row: dict[str, Any], thresholds: dict[str, float]) -> dict[str, float] | None:
    """
    Same as _row_vars, but if the row is marked overall CRITICAL and the score is missing
    or below the configured CRITICAL band minimum, coerce so AUTO rules stay aligned with UI bands.
    """
    ov_min = float(thresholds.get("overall", 34.0))
    out = _row_vars(row)
    lv = str(row.get("overall_risk_level") or "").strip().upper()
    if out is not None:
        if lv == "CRITICAL" and out.get("overall") is not None and out["overall"] + 1e-9 < ov_min:
            out["overall"] = ov_min
        return out
    if lv != "CRITICAL":
        return None
    mapping = {
        "overall": "overall_risk_score",
        "performance": "performance_risk_score",
        "financial": "financial_risk_score",
        "geo": "geopolitical_risk_score",
        "dependency": "dependency_risk_score",
    }
    merged: dict[str, float] = {"overall": ov_min}
    for short, key in mapping.items():
        if short == "overall":
            continue
        v = row.get(key)
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if math.isnan(fv):
            continue
        merged[short] = fv
    return merged


_PILLAR_LABELS = {
    "overall": "overall",
    "performance": "performance",
    "financial": "financial",
    "geo": "geopolitical",
    "dependency": "dependency",
}


def _dominant_pillar(vars_: dict[str, float]) -> tuple[str, float] | None:
    """Highest non-overall pillar score (for context)."""
    best_k: str | None = None
    best_v = -math.inf
    for k, v in vars_.items():
        if k == "overall":
            continue
        if v > best_v:
            best_v = v
            best_k = k
    if best_k is None:
        return None
    return best_k, best_v


def _rule_primary_dimension(rule_id: str) -> str | None:
    rid = rule_id.lower()
    for key in ("financial", "geo", "dependency", "performance", "overall"):
        if key in rid:
            return key
    return None


def _level_str(row: dict[str, Any], level_key: str) -> str | None:
    v = row.get(level_key)
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _trend_narrative(tm: dict[str, Any]) -> tuple[str, str]:
    """(one_line_summary, paragraph_sentence)."""
    direction = str(tm.get("trend_direction") or "")
    if direction == "insufficient_data":
        return (
            "Trend: not enough snapshot history yet (refresh again after more snapshots).",
            "Stored snapshot history is too thin to compare against a prior point; "
            "the next overview refresh with snapshots enabled will establish a trend.",
        )
    arrow = str(tm.get("trend_arrow") or "")
    delta = tm.get("risk_change")
    parts = [f"Trend: {direction}" + (f" {arrow}".rstrip() if arrow else "")]
    if delta is not None:
        parts.append(f"overall change {delta:+.2f} vs previous snapshot")
    one = ". ".join(parts) + "."
    newest = tm.get("newest_captured_at")
    prev = tm.get("previous_captured_at")
    detail = one
    if newest and prev:
        detail += f" Compared {newest} to {prev}."
    npts = tm.get("points_available")
    if isinstance(npts, int) and npts >= 2:
        detail += f" ({npts} snapshot points on file.)"
    return one, detail


def _build_auto_description(
    srm_root: Path,
    row: dict[str, Any],
    rule_id: str,
    expr: str,
    vars_: dict[str, float],
) -> tuple[str, dict[str, Any]]:
    """Build meaningful alert description with actionable insight."""
    sid = str(row.get("supplier_id") or "").strip()
    sname = str(row.get("supplier_name") or sid)
    tm = srm_store.supplier_snapshot_trend_metrics(srm_root, sid, limit_points=30) if sid else {}
    trend_one, trend_detail = _trend_narrative(tm)

    overall = vars_.get("overall")
    dom = _dominant_pillar(vars_)

    # Build pillar breakdown
    pillar_scores = []
    for short, label in _PILLAR_LABELS.items():
        if short == "overall":
            continue
        s = vars_.get(short)
        if s is not None:
            pillar_scores.append((label.title(), s))
    pillar_scores.sort(key=lambda x: x[1], reverse=True)

    # Risk levels
    levels = {}
    for lk, vk in (
        ("overall_risk_level", "Overall"),
        ("performance_risk_level", "Operational"),
        ("financial_risk_level", "Financial"),
        ("geopolitical_risk_level", "Geopolitical"),
        ("dependency_risk_level", "Dependency"),
    ):
        lv = _level_str(row, lk)
        if lv:
            levels[vk] = lv

    # Build description paragraphs
    lines = []

    # Opening: what happened
    lines.append(
        f"{sname} ({sid}) has breached the critical risk threshold with an overall score of "
        f"{overall:.1f}/100." if overall is not None else
        f"{sname} ({sid}) has breached the critical risk threshold."
    )

    # Top driver explanation
    if dom:
        dk, dv = dom
        driver_label = _PILLAR_LABELS.get(dk, dk).title()
        lines.append(
            f"Primary risk driver: {driver_label} risk at {dv:.1f}/100. "
            f"This is the highest scoring pillar and should be prioritized for review."
        )

    # Full pillar breakdown
    if pillar_scores:
        breakdown = ", ".join(f"{lab} {sc:.1f}" for lab, sc in pillar_scores)
        lines.append(f"Pillar breakdown: {breakdown}.")

    # Risk levels
    if levels:
        level_str = ", ".join(f"{k}: {v}" for k, v in levels.items())
        lines.append(f"Current risk levels — {level_str}.")

    # Trend
    lines.append(trend_detail)

    # Actionable recommendation
    lines.append(
        f"Recommended action: Review alternate suppliers for {sid} to mitigate supply chain disruption risk. "
        f"Consider dual-sourcing or qualification of backup vendors for shared materials."
    )

    body = "\n\n".join(lines).strip()

    # Summary for UI snippet
    driver_hint = f" driven by {_PILLAR_LABELS.get(dom[0], dom[0]).title()} risk ({dom[1]:.1f})" if dom else ""
    summary = (
        f"Overall risk CRITICAL ({overall:.1f}/100){driver_hint}. "
        f"{trend_one}"
    ) if overall is not None else f"Overall risk CRITICAL.{driver_hint} {trend_one}"

    ctx_extra: dict[str, Any] = {
        "summary": summary[:500],
        "primary_risk_driver": _PILLAR_LABELS.get(dom[0], dom[0]).title() if dom else "overall",
        "scores_at_alert": dict(vars_),
        "risk_levels": {
            "overall": _level_str(row, "overall_risk_level"),
            "performance": _level_str(row, "performance_risk_level"),
            "financial": _level_str(row, "financial_risk_level"),
            "geopolitical": _level_str(row, "geopolitical_risk_level"),
            "dependency": _level_str(row, "dependency_risk_level"),
        },
        "trend_direction": tm.get("trend_direction"),
        "trend_risk_change": tm.get("risk_change"),
        "trend_detail": trend_one,
        "snapshot_points_available": tm.get("points_available"),
        "pillar_breakdown": {lab.lower(): sc for lab, sc in pillar_scores},
    }

    return body[:4000], ctx_extra


def scan_and_create_alerts(
    srm_root: Path,
    rows: list[dict[str, Any]],
    *,
    dry_run: bool = False,
    supplier_ids: set[str] | None = None,
) -> dict[str, Any]:
    """
    Evaluate rules per supplier; create AUTO alerts when condition holds and no open duplicate.
    """
    if os.environ.get("SRM_AUTO_ALERTS_ENABLED", "1").strip().lower() in ("0", "false", "no"):
        return {"skipped": True, "reason": "SRM_AUTO_ALERTS_ENABLED is off", "created": [], "evaluated": 0}

    cfg = load_rules(srm_root)
    if not cfg.get("enabled", True):
        return {"skipped": True, "reason": "rules disabled in config", "created": [], "evaluated": 0}

    rules = cfg.get("rules") or []
    created: list[dict[str, Any]] = []
    evaluated = 0
    crit_thresholds = _synced_critical_thresholds(srm_root)

    for row in rows:
        sid = str(row.get("supplier_id") or "").strip()
        if not sid:
            continue
        if supplier_ids is not None and sid not in supplier_ids:
            continue
        vars_ = _row_vars_for_auto_alert(row, crit_thresholds)
        if not vars_:
            continue
        evaluated += 1
        sname = str(row.get("supplier_name") or sid)

        for rule in rules:
            rid = str(rule.get("id") or "").strip()
            expr, req_var = _resolve_rule_expr(rule, crit_thresholds)
            if not rid or not expr:
                continue
            if req_var and req_var not in vars_:
                continue
            try:
                ok = eval_expression(expr, vars_) >= 0.5
            except SafeEvalError:
                logger.warning("auto_alert rule %s expr error: %s vars=%s", rid, expr, sorted(vars_.keys()))
                continue
            except Exception:
                logger.exception("auto_alert rule %s failed", rid)
                continue
            if not ok:
                continue

            title_t = str(rule.get("title_template") or f"AUTO: {rid}")
            title = title_t.format(supplier_id=sid, supplier_name=sname)
            severity = str(rule.get("severity") or "medium")
            body_text, ctx_extra = _build_auto_description(srm_root, row, rid, expr, vars_)
            ctx = {"rule_id": rid, "condition_expr": expr, "variables": vars_, **ctx_extra}

            if dry_run:
                created.append({"supplier_id": sid, "rule_id": rid, "title": title, "dry_run": True})
                continue

            if srm_store.has_open_auto_alert_for_rule(srm_root, sid, rid):
                continue

            out = srm_store.create_alert(
                srm_root,
                supplier_id=sid,
                alert_type="AUTO",
                title=title[:500],
                body=body_text,
                severity=severity,
                risk_context=ctx,
                correlation_id=get_correlation_id(),
            )
            alert_row = {
                "id": out["id"],
                "public_id": out["public_id"],
                "alert_type": "AUTO",
                "severity": severity,
                "title": title[:500],
                "supplier_id": sid,
                "status": "open",
                "created_at": out["created_at"],
            }
            events_outbound.emit_alert_created(alert_row, correlation_id=get_correlation_id())
            created.append({"supplier_id": sid, "rule_id": rid, "alert": out})

    out: dict[str, Any] = {"skipped": False, "created": created, "evaluated": evaluated, "dry_run": dry_run}
    if supplier_ids is not None:
        out["supplier_ids_scoped"] = len(supplier_ids)
    return out
