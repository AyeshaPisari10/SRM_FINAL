"""
Allow-listed analytics queries for dashboards and chat tools (no arbitrary SQL).

Callers pass get_overview() to avoid circular imports with app.py.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from analytics import rag_store, srm_store

_risk_engine_by_root: dict[str, Any] = {}


def _get_risk_engine(srm_root: Path) -> Any:
    """Lazy singleton RiskEngine per srm_root (heavy CSV load)."""
    from analytics.risk_api import RiskEngine

    key = str(srm_root.resolve())
    if key not in _risk_engine_by_root:
        _risk_engine_by_root[key] = RiskEngine(srm_root)
    return _risk_engine_by_root[key]


def _po_operational_monthly_trend(srm_root: Path, *, limit_months: int = 24) -> dict[str, Any]:
    """
    Monthly rollups from Processed_data/po_data.csv (Excel export equivalent).
    Bucket = calendar month of arrival_date; requires arrival for delay/quality context.
    """
    import pandas as pd

    po_path = srm_root / "Processed_data" / "po_data.csv"
    if not po_path.exists():
        return {"points": [], "source_file": str(po_path), "note": "po_data.csv missing"}

    po = pd.read_csv(po_path)
    if po.empty:
        return {"points": [], "note": "empty po_data"}

    po["arrival_date"] = pd.to_datetime(po["arrival_date"], errors="coerce")
    po["po_due_date"] = pd.to_datetime(po["po_due_date"], errors="coerce")
    po = po[po["arrival_date"].notna()].copy()
    if po.empty:
        return {"points": [], "note": "no rows with arrival_date"}

    po["delivery_delay_days"] = (po["arrival_date"] - po["po_due_date"]).dt.days
    pq = pd.to_numeric(po["po_quantity"], errors="coerce")
    sq = pd.to_numeric(po["shipped_quantity"], errors="coerce")
    rj = pd.to_numeric(po["rm_rejected"], errors="coerce")
    po["fill_rate_pct"] = (sq / pq.replace(0, pd.NA)) * 100.0
    po["rejection_rate_pct"] = (rj / sq.replace(0, pd.NA)) * 100.0
    po["quality_score"] = pd.to_numeric(po.get("quality_score"), errors="coerce")

    po["month"] = po["arrival_date"].dt.to_period("M")
    g = (
        po.groupby("month", as_index=False)
        .agg(
            avg_delivery_delay_days=("delivery_delay_days", "mean"),
            avg_quality_score=("quality_score", "mean"),
            avg_fill_rate_pct=("fill_rate_pct", "mean"),
            avg_rejection_rate_pct=("rejection_rate_pct", "mean"),
            po_line_count=("supplier_id", "count"),
        )
        .sort_values("month")
    )
    cap = max(1, min(int(limit_months), 120))
    if len(g) > cap:
        g = g.tail(cap)

    points: list[dict[str, Any]] = []
    for _, row in g.iterrows():
        m = row["month"]
        period = f"{m.year}-{m.month:02d}" if hasattr(m, "year") else str(m)
        points.append(
            {
                "period": period,
                "avg_delivery_delay_days": round(float(row["avg_delivery_delay_days"]), 3)
                if pd.notna(row["avg_delivery_delay_days"])
                else None,
                "avg_quality_score": round(float(row["avg_quality_score"]), 3)
                if pd.notna(row["avg_quality_score"])
                else None,
                "avg_fill_rate_pct": round(float(row["avg_fill_rate_pct"]), 3)
                if pd.notna(row["avg_fill_rate_pct"])
                else None,
                "avg_rejection_rate_pct": round(float(row["avg_rejection_rate_pct"]), 3)
                if pd.notna(row["avg_rejection_rate_pct"])
                else None,
                "po_line_count": int(row["po_line_count"]),
            }
        )

    return {
        "points": points,
        "source_file": str(po_path),
        "bucket": "calendar_month_of_arrival_date",
    }


ALLOWED_QUERIES = frozenset({
    "store_health",
    "portfolio_summary",
    "alert_statistics",
    "snapshot_portfolio_trend",
    "po_operational_monthly_trend",
    "snapshot_daily_trend",
    "supplier_snapshot_series",
    "supplier_risk_trend",
    "supplier_subscore_ranking",
    "top_risk_suppliers",
    "country_risk_summary",
    "pillar_level_distribution",
    "critical_supplier_list",
    "multi_pillar_critical",
    "alternate_count_for_critical",
    "ranked_alternates_for_supplier",
    "spend_at_risk",
    "supplier_trend_movers",
    "risk_scores_export",
})

# Allowed (component_group, component_key) pairs — no arbitrary keys from user input.
SUBSCORE_KEYS: dict[str, frozenset[str]] = {
    "geo_components": frozenset({
        "weather_severity_risk",
        "earthquake_risk",
        "disaster_alert_risk",
        "news_sentiment_risk",
    }),
    "perf_components": frozenset({
        "delivery_risk",
        "quality_risk",
        "fill_rate_risk",
        "rejection_risk",
    }),
    "fin_components": frozenset({
        "debt_risk",
        "liquidity_risk",
        "profitability_risk",
        "volatility_risk",
        "market_trend_risk",
        "news_sentiment_risk",
    }),
    "dep_components": frozenset({
        "spend_concentration_risk",
        "material_single_source_risk",
        "geographic_concentration_risk",
        "spend_volatility_risk",
        "lead_time_risk",
    }),
}

_PILLAR_FOR_GROUP: dict[str, str] = {
    "geo_components": "geopolitical_risk_score",
    "perf_components": "performance_risk_score",
    "fin_components": "financial_risk_score",
    "dep_components": "dependency_risk_score",
}


def run_query(
    name: str,
    params: dict[str, Any],
    *,
    srm_root: Path,
    get_overview: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    name = (name or "").strip()
    if name not in ALLOWED_QUERIES:
        raise ValueError(f"unknown query '{name}'; allowed: {sorted(ALLOWED_QUERIES)}")

    if name == "store_health":
        p = srm_store.db_path(srm_root)
        return {
            "sqlite_path": str(p),
            "exists": p.exists(),
            "rag_chunks": rag_store.rag_chunk_count(srm_root),
        }

    if name == "portfolio_summary":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        if not rows:
            return {"supplier_count": 0, "summary": ov.get("summary"), "meta": ov.get("meta")}

        def avg(key: str) -> float | None:
            vals = []
            for r in rows:
                v = r.get(key)
                if v is None:
                    continue
                try:
                    x = float(v)
                except (TypeError, ValueError):
                    continue
                if not math.isnan(x):
                    vals.append(x)
            if not vals:
                return None
            return round(sum(vals) / len(vals), 4)

        def level_counts(level_key: str) -> dict[str, int]:
            m: dict[str, int] = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0, "OTHER": 0}
            for r in rows:
                lv = str(r.get(level_key) or "").strip().upper()
                if lv in m:
                    m[lv] += 1
                elif lv:
                    m["OTHER"] += 1
            return m

        return {
            "supplier_count": len(rows),
            "summary": ov.get("summary"),
            "meta": ov.get("meta"),
            "averages": {
                "overall_risk_score": avg("overall_risk_score"),
                "performance_risk_score": avg("performance_risk_score"),
                "financial_risk_score": avg("financial_risk_score"),
                "geopolitical_risk_score": avg("geopolitical_risk_score"),
                "dependency_risk_score": avg("dependency_risk_score"),
            },
            "level_counts_overall": level_counts("overall_risk_level"),
        }

    if name == "alert_statistics":
        return srm_store.alert_statistics(srm_root)

    if name == "snapshot_portfolio_trend":
        lim = int(params.get("limit_points") or 90)
        return {"points": srm_store.snapshot_portfolio_trend(srm_root, limit_points=lim)}

    if name == "po_operational_monthly_trend":
        lim = int(params.get("limit_months") or 24)
        return _po_operational_monthly_trend(srm_root, limit_months=lim)

    if name == "snapshot_daily_trend":
        lim = int(params.get("limit_days") or 365)
        return {"points": srm_store.list_daily_rollups(srm_root, limit=lim)}

    if name == "supplier_snapshot_series":
        sid = str(params.get("supplier_id") or "").strip()
        if not sid:
            raise ValueError("supplier_id is required for supplier_snapshot_series")
        lim = int(params.get("limit") or 200)
        rows = srm_store.list_snapshots(srm_root, supplier_id=sid, limit=lim)
        series = []
        for r in reversed(rows):
            series.append(
                {
                    "captured_at": r.get("captured_at"),
                    "source": r.get("source"),
                    "overall_score": r.get("overall_score"),
                    "overall_level": r.get("overall_level"),
                    "performance_score": r.get("performance_score"),
                    "financial_score": r.get("financial_score"),
                    "geo_score": r.get("geo_score"),
                    "dependency_score": r.get("dependency_score"),
                }
            )
        return {"supplier_id": sid, "points": series}

    if name == "supplier_risk_trend":
        sid = str(params.get("supplier_id") or "").strip()
        if not sid:
            raise ValueError("supplier_id is required for supplier_risk_trend")
        lim = int(params.get("limit_points") or 30)
        return srm_store.supplier_snapshot_trend_metrics(srm_root, sid, limit_points=lim)

    if name == "supplier_subscore_ranking":
        group = str(params.get("component_group") or "").strip()
        key = str(params.get("component_key") or "").strip()
        if group not in SUBSCORE_KEYS:
            raise ValueError(
                f"component_group must be one of: {', '.join(sorted(SUBSCORE_KEYS))}",
            )
        allowed = SUBSCORE_KEYS[group]
        if key not in allowed:
            raise ValueError(f"component_key '{key}' not allowed for {group}; allowed: {sorted(allowed)}")
        lim = int(params.get("limit") or 15)
        lim = max(1, min(lim, 100))
        pillar_key = _PILLAR_FOR_GROUP[group]
        ov = get_overview()
        rows = ov.get("suppliers") or []
        scored: list[dict[str, Any]] = []
        for r in rows:
            comp = r.get(group)
            if not isinstance(comp, dict):
                continue
            v = comp.get(key)
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if math.isnan(fv):
                continue
            scored.append(
                {
                    "supplier_id": r.get("supplier_id"),
                    "supplier_name": r.get("supplier_name"),
                    "subscore": round(fv, 4),
                    "pillar_score": r.get(pillar_key),
                }
            )
        scored.sort(key=lambda x: (-float(x["subscore"]), str(x.get("supplier_id") or "")))
        scored = scored[:lim]
        return {
            "component_group": group,
            "component_key": key,
            "pillar_field": pillar_key,
            "suppliers": scored,
        }

    if name == "top_risk_suppliers":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        pillar = str(params.get("pillar") or "overall").strip().lower()
        score_key_map = {
            "overall": "overall_risk_score",
            "operational": "performance_risk_score",
            "performance": "performance_risk_score",
            "financial": "financial_risk_score",
            "geopolitical": "geopolitical_risk_score",
            "dependency": "dependency_risk_score",
        }
        score_key = score_key_map.get(pillar, "overall_risk_score")
        level_key = score_key.replace("_score", "_level")
        lim = int(params.get("limit") or 10)
        scored = []
        for r in rows:
            v = r.get(score_key)
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if math.isnan(fv):
                continue
            scored.append({
                "supplier_id": r.get("supplier_id"),
                "supplier_name": r.get("supplier_name"),
                "country": r.get("country"),
                "score": round(fv, 2),
                "level": str(r.get(level_key) or "").upper(),
            })
        scored.sort(key=lambda x: -x["score"])
        return {"pillar": pillar, "score_field": score_key, "suppliers": scored[:lim]}

    if name == "country_risk_summary":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        by_country: dict[str, dict[str, Any]] = {}
        for r in rows:
            c = str(r.get("country") or "Unknown").strip() or "Unknown"
            if c not in by_country:
                by_country[c] = {"country": c, "count": 0, "scores": [], "levels": {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}}
            by_country[c]["count"] += 1
            lv = str(r.get("overall_risk_level") or "").upper()
            if lv in by_country[c]["levels"]:
                by_country[c]["levels"][lv] += 1
            v = r.get("overall_risk_score")
            if v is not None:
                try:
                    fv = float(v)
                    if not math.isnan(fv):
                        by_country[c]["scores"].append(fv)
                except (TypeError, ValueError):
                    pass
        result_list = []
        for c, info in by_country.items():
            avg = round(sum(info["scores"]) / len(info["scores"]), 2) if info["scores"] else None
            result_list.append({
                "country": c,
                "supplier_count": info["count"],
                "avg_overall_risk": avg,
                "high_critical_count": info["levels"]["HIGH"] + info["levels"]["CRITICAL"],
                "levels": info["levels"],
            })
        result_list.sort(key=lambda x: -(x["high_critical_count"]))
        return {"countries": result_list}

    if name == "pillar_level_distribution":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        pillars = {
            "overall": "overall_risk_level",
            "operational": "performance_risk_level",
            "financial": "financial_risk_level",
            "geopolitical": "geopolitical_risk_level",
            "dependency": "dependency_risk_level",
        }
        dist: dict[str, dict[str, int]] = {}
        for label, key in pillars.items():
            d = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
            for r in rows:
                lv = str(r.get(key) or "").upper()
                if lv in d:
                    d[lv] += 1
            dist[label] = d
        return {"total_suppliers": len(rows), "distributions": dist}

    if name == "critical_supplier_list":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        pillar = str(params.get("pillar") or "overall").strip().lower()
        level_key_map = {
            "overall": "overall_risk_level",
            "operational": "performance_risk_level",
            "financial": "financial_risk_level",
            "geopolitical": "geopolitical_risk_level",
            "dependency": "dependency_risk_level",
        }
        score_key_map2 = {
            "overall": "overall_risk_score",
            "operational": "performance_risk_score",
            "financial": "financial_risk_score",
            "geopolitical": "geopolitical_risk_score",
            "dependency": "dependency_risk_score",
        }
        level_key2 = level_key_map.get(pillar, "overall_risk_level")
        score_key2 = score_key_map2.get(pillar, "overall_risk_score")
        critical = []
        for r in rows:
            lv = str(r.get(level_key2) or "").upper()
            if lv == "CRITICAL":
                critical.append({
                    "supplier_id": r.get("supplier_id"),
                    "supplier_name": r.get("supplier_name"),
                    "country": r.get("country"),
                    "score": r.get(score_key2),
                })
        critical.sort(key=lambda x: -(float(x["score"] or 0)))
        return {"pillar": pillar, "count": len(critical), "suppliers": critical}

    if name == "multi_pillar_critical":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        multi = []
        pillar_levels = {
            "operational": "performance_risk_level",
            "financial": "financial_risk_level",
            "geopolitical": "geopolitical_risk_level",
            "dependency": "dependency_risk_level",
        }
        for r in rows:
            crit_pillars = []
            for label, key in pillar_levels.items():
                if str(r.get(key) or "").upper() == "CRITICAL":
                    crit_pillars.append(label)
            if len(crit_pillars) > 1:
                multi.append({
                    "supplier_id": r.get("supplier_id"),
                    "supplier_name": r.get("supplier_name"),
                    "critical_pillars": crit_pillars,
                    "overall_score": r.get("overall_risk_score"),
                })
        return {"count": len(multi), "suppliers": multi}

    if name == "alternate_count_for_critical":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        critical_ids = [
            r.get("supplier_id") for r in rows
            if str(r.get("overall_risk_level") or "").upper() == "CRITICAL"
        ]
        return {"critical_supplier_count": len(critical_ids), "supplier_ids": critical_ids[:20]}

    if name == "ranked_alternates_for_supplier":
        from analytics import alternate_engine, alternate_ranking

        sid = str(params.get("supplier_id") or "").strip()
        if not sid:
            raise ValueError("supplier_id is required for ranked_alternates_for_supplier")
        lim = max(1, min(int(params.get("limit") or 20), 50))
        mc = params.get("material_code")
        mc = str(mc).strip() if mc else None
        fp = params.get("full_pipeline", True)
        if isinstance(fp, str):
            fp = fp.strip().lower() in ("1", "true", "yes")
        engine = _get_risk_engine(srm_root)
        ov = get_overview()
        by_id = {str(r.get("supplier_id")): r for r in (ov.get("suppliers") or [])}
        if fp:
            out = alternate_engine.evaluate_alternates_full_pipeline(
                engine,
                srm_root,
                sid,
                material_code=mc,
                limit=lim,
                overview_by_id=by_id,
            )
        else:
            raw = engine.get_alternate_suppliers(sid, material_code=mc, limit=min(lim, 200))
            alts = raw.get("alternates") or []
            focal_row = by_id.get(sid)
            pref = srm_store.preferred_alternate_ids_for_focal(srm_root, sid, limit=80)
            ranked = alternate_ranking.rank_alternates(
                srm_root,
                sid,
                focal_row,
                list(alts),
                by_id,
                user_preferred_alternate_ids=pref,
            )
            out = {
                "focal_supplier_id": sid,
                "alternates": ranked[:lim],
                "ranking": {"enabled": True, "mode": "legacy_ranked"},
            }
        alts = out.get("alternates") or []
        slim: list[dict[str, Any]] = []
        for a in alts[:lim]:
            aid = str(a.get("supplier_id") or "")
            lr = a.get("live_risk") if isinstance(a.get("live_risk"), dict) else {}
            slim.append({
                "supplier_id": aid,
                "supplier_name": a.get("supplier_name") or (by_id.get(aid) or {}).get("supplier_name"),
                "shared_material_count": a.get("shared_material_count"),
                "rank_index": a.get("rank_index"),
                "rank_score": a.get("rank_score"),
                "pipeline_final_score": a.get("pipeline_final_score"),
                "batch_overall_risk_score": a.get("batch_overall_risk_score"),
                "live_overall_risk_score": lr.get("overall_risk_score") if lr else None,
            })
        mode = (out.get("ranking") or {}).get("mode", "full_pipeline")
        return {
            "focal_supplier_id": sid,
            "ranking_mode": mode,
            "alternate_count": len(slim),
            "alternates": slim,
        }

    if name == "spend_at_risk":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        total_spend = 0.0
        risk_spend = 0.0
        for r in rows:
            spend = r.get("total_spend")
            if spend is None:
                continue
            try:
                sv = float(spend)
            except (TypeError, ValueError):
                continue
            if math.isnan(sv):
                continue
            total_spend += sv
            lv = str(r.get("overall_risk_level") or "").upper()
            if lv in ("HIGH", "CRITICAL"):
                risk_spend += sv
        pct = round(100 * risk_spend / total_spend, 2) if total_spend > 0 else None
        return {
            "total_spend": round(total_spend, 2),
            "spend_at_risk": round(risk_spend, 2),
            "pct_at_risk": pct,
        }

    if name == "supplier_trend_movers":
        direction = str(params.get("direction") or "worsening").strip().lower()
        lim = int(params.get("limit") or 15)
        trend_pts = srm_store.snapshot_portfolio_trend(srm_root, limit_points=5)
        if len(trend_pts) < 2:
            return {"direction": direction, "count": 0, "suppliers": [],
                    "note": "Not enough snapshots to detect trends. Need at least 2 portfolio snapshots."}
        latest_ts = trend_pts[0].get("captured_at", "")
        prev_ts = trend_pts[1].get("captured_at", "")
        latest_rows = srm_store.list_snapshots(
            srm_root, captured_after=prev_ts, limit=2000
        )
        latest_by_id: dict[str, dict] = {}
        prev_by_id: dict[str, dict] = {}
        for r in latest_rows:
            sid = r.get("supplier_id")
            ts = r.get("captured_at", "")
            if not sid:
                continue
            if ts >= latest_ts:
                latest_by_id.setdefault(sid, r)
            elif ts >= prev_ts and ts < latest_ts:
                prev_by_id.setdefault(sid, r)
        if not latest_by_id or not prev_by_id:
            all_rows = srm_store.list_snapshots(srm_root, limit=5000)
            ts_set: set[str] = set()
            for r in all_rows:
                ts_set.add(r.get("captured_at", ""))
            sorted_ts = sorted(ts_set, reverse=True)
            if len(sorted_ts) < 2:
                return {"direction": direction, "count": 0, "suppliers": [],
                        "note": "Only one snapshot batch exists — cannot compare."}
            t_latest = sorted_ts[0]
            t_prev = sorted_ts[1]
            latest_by_id = {}
            prev_by_id = {}
            for r in all_rows:
                sid = r.get("supplier_id")
                ts = r.get("captured_at", "")
                if sid and ts == t_latest:
                    latest_by_id.setdefault(sid, r)
                elif sid and ts == t_prev:
                    prev_by_id.setdefault(sid, r)
        deltas: list[dict] = []
        for sid, curr_r in latest_by_id.items():
            prev_r = prev_by_id.get(sid)
            if not prev_r:
                continue
            try:
                curr = float(curr_r.get("overall_score", 0))
                prev = float(prev_r.get("overall_score", 0))
            except (TypeError, ValueError):
                continue
            delta = curr - prev
            if abs(delta) < 0.01:
                continue
            deltas.append({
                "supplier_id": sid,
                "supplier_name": curr_r.get("supplier_name", sid),
                "current_score": round(curr, 2),
                "previous_score": round(prev, 2),
                "delta": round(delta, 2),
                "current_level": curr_r.get("overall_level", ""),
            })
        if direction == "improving":
            deltas = [d for d in deltas if d["delta"] < 0]
            deltas.sort(key=lambda x: x["delta"])
        else:
            deltas = [d for d in deltas if d["delta"] > 0]
            deltas.sort(key=lambda x: -x["delta"])
        return {"direction": direction, "count": len(deltas), "suppliers": deltas[:lim]}

    if name == "risk_scores_export":
        return {"export_path": "/api/export/risk-scores.csv"}

    raise RuntimeError("unhandled query")
