"""
Bounded JSON payload for supplier AI (recommendation / critic). Keeps tokens small and auditable.

Strict caps (override via env): SRM_AI_MAX_DRIVERS, SRM_AI_MAX_RECENT_ALERTS, SRM_AI_MAX_SIMILAR_CASES
RAG quality floor: SRM_RAG_SIMILAR_MIN_COSINE (default 0.22)
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from analytics import azure_llm, rag_store, srm_store

logger = logging.getLogger(__name__)

_SIMILAR_CASE_SOURCES = ("decision_memory", "alert_decisions", "alert_memory")


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, min(50, int(os.environ.get(name, str(default)) or default)))
    except ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)) or default)
    except ValueError:
        return default


def _load_overall_weights(srm_root: Path) -> dict[str, float]:
    p = srm_root / "analytics" / "config" / "po_analytics_rules.json"
    try:
        with open(p, encoding="utf-8") as f:
            cfg = json.load(f)
        w = (cfg.get("overall_risk") or {}).get("weights") or {}
        out = {str(k): float(v) for k, v in w.items() if v is not None}
        if out:
            return out
    except Exception:
        logger.debug("ai_input: could not load overall weights from config", exc_info=True)
    return {"performance": 0.30, "financial": 0.25, "geopolitical": 0.20, "dependency": 0.25}


def compute_root_cause_contribution_pct(row: dict[str, Any], srm_root: Path) -> dict[str, Any]:
    """
    Deterministic share of weighted pillar stress (no LLM).
    Uses weights from po_analytics_rules.json overall_risk.weights (not LLM).
    """
    weights = _load_overall_weights(srm_root)
    keys = [
        ("performance", "performance_risk_score"),
        ("financial", "financial_risk_score"),
        ("geopolitical", "geopolitical_risk_score"),
        ("dependency", "dependency_risk_score"),
    ]
    terms: dict[str, float] = {}
    raw_scores: dict[str, float | None] = {}
    for pillar, col in keys:
        v = row.get(col)
        try:
            s = float(v) if v is not None else None
        except (TypeError, ValueError):
            s = None
        if s is None:
            raw_scores[pillar] = None
            continue
        s = max(0.0, min(100.0, s))
        raw_scores[pillar] = round(s, 2)
        w = float(weights.get(pillar, 0.25))
        terms[pillar] = w * s
    denom = sum(terms.values())
    pct: dict[str, float | None] = {}
    for pillar in terms:
        pct[pillar] = round(100.0 * terms[pillar] / denom, 2) if denom > 0 else None
    pillar_keys = ("performance", "financial", "geopolitical", "dependency")
    return {
        "pillar_scores": raw_scores,
        "weights_used": {k: float(weights.get(k, 0)) for k in pillar_keys},
        "weighted_terms": {k: round(v, 4) for k, v in terms.items()},
        "contribution_pct": pct,
    }


def _row_float(row: dict, key: str) -> float | None:
    v = row.get(key)
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def extract_deterministic_drivers(row: dict[str, Any], *, max_n: int = 5) -> list[dict[str, Any]]:
    """Structured drivers from component dicts + high pillar scores (rules only)."""
    out: list[dict[str, Any]] = []
    perf = row.get("perf_components") or {}
    dep = row.get("dep_components") or {}
    if isinstance(perf, dict):
        for k, v in perf.items():
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv >= 35:
                out.append(
                    {
                        "id": f"perf:{k}",
                        "pillar": "operational",
                        "component": str(k),
                        "score": round(fv, 2),
                        "label": f"Operational sub-score {k} is elevated ({fv:.1f}/100)",
                    }
                )
    if isinstance(dep, dict):
        for k, v in dep.items():
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv >= 35:
                out.append(
                    {
                        "id": f"dep:{k}",
                        "pillar": "dependency",
                        "component": str(k),
                        "score": round(fv, 2),
                        "label": f"Dependency sub-score {k} is elevated ({fv:.1f}/100)",
                    }
                )
    for pillar, col, label in (
        ("operational", "performance_risk_score", "Operational"),
        ("financial", "financial_risk_score", "Financial"),
        ("geopolitical", "geopolitical_risk_score", "Geopolitical"),
        ("dependency", "dependency_risk_score", "Dependency"),
    ):
        s = _row_float(row, col)
        if s is not None and s >= 55:
            out.append(
                {
                    "id": f"pillar:{pillar}",
                    "pillar": pillar,
                    "component": col,
                    "score": round(s, 2),
                    "label": f"{label} pillar score is high ({s:.1f}/100)",
                }
            )
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for d in sorted(out, key=lambda x: -float(x.get("score") or 0)):
        i = str(d.get("id"))
        if i in seen:
            continue
        seen.add(i)
        deduped.append(d)
        if len(deduped) >= max_n:
            break
    return deduped


def _recent_alerts_payload(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        out.append(
            {
                "public_id": r.get("public_id"),
                "alert_type": r.get("alert_type"),
                "severity": r.get("severity"),
                "status": r.get("status"),
                "title": (r.get("title") or "")[:200],
                "created_at": r.get("created_at"),
            }
        )
    return out


def _similar_cases(
    srm_root: Path,
    row: dict[str, Any],
    drivers: list[dict[str, Any]],
    *,
    top_k: int = 3,
    min_cosine: float = 0.22,
) -> list[dict[str, Any]]:
    if not azure_llm.embeddings_configured() or rag_store.rag_chunk_count(srm_root) == 0:
        return []
    parts = [str(row.get("supplier_id") or ""), str(row.get("supplier_name") or "")]
    parts.extend(str(d.get("label") or "") for d in drivers[:3])
    qtext = " ".join(p for p in parts if p).strip()[:1200]
    if len(qtext) < 8:
        return []
    try:
        qemb = azure_llm.embed_texts([qtext], batch_size=1)[0]
        hits = rag_store.rag_search(
            srm_root,
            qemb,
            top_k=max(top_k, 24),
            sources=list(_SIMILAR_CASE_SOURCES),
            apply_memory_weighting=True,
            min_cosine_similarity=min_cosine,
        )
    except Exception:
        logger.exception("similar_cases embedding search failed")
        return []
    slim: list[dict[str, Any]] = []
    for h in hits[:top_k]:
        slim.append(
            {
                "source": h.get("source"),
                "chunk_key": h.get("chunk_key"),
                "excerpt": (h.get("body") or "")[:400],
                "cosine_similarity": h.get("cosine_similarity"),
                "retrieval_score": round(float(h.get("score") or 0), 4),
            }
        )
    return slim


def curated_facts_for_llm(full: dict[str, Any]) -> dict[str, Any]:
    """
    Fixed schema passed to recommendation + critic: only scores, drivers, alerts, cases, root-cause %.
    """
    rc = full.get("root_cause_contribution_pct")
    if not isinstance(rc, dict):
        inner = full.get("root_cause_full") if isinstance(full.get("root_cause_full"), dict) else {}
        rc = inner.get("contribution_pct") if isinstance(inner, dict) else {}
    if not isinstance(rc, dict):
        rc = {}
    out: dict[str, Any] = {
        "risk_scores": full.get("risk_scores") or {},
        "drivers": full.get("drivers") or [],
        "recent_alerts": full.get("recent_alerts") or [],
        "similar_cases": full.get("similar_cases") or [],
        "root_cause_contribution_pct": dict(rc),
        "note": full.get("note", ""),
    }
    for k in ("supplier_id", "supplier_name", "country", "user_clarifications", "correlation_id"):
        if full.get(k) is not None:
            out[k] = full[k]
    if full.get("tracked_alternate_preferences"):
        out["tracked_alternate_preferences"] = full["tracked_alternate_preferences"]
    return out


def build_ai_input(
    srm_root: Path,
    row: dict[str, Any],
    *,
    correlation_id: str | None = None,
    enhance_drivers_llm: bool | None = None,
    user_clarifications: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Full record for storage + API; use curated_facts_for_llm() for LLM user JSON.
    """
    max_d = _int_env("SRM_AI_MAX_DRIVERS", 5) or 5
    max_a = _int_env("SRM_AI_MAX_RECENT_ALERTS", 3) or 3
    max_s = _int_env("SRM_AI_MAX_SIMILAR_CASES", 3) or 3
    min_cos = max(0.0, min(0.99, _float_env("SRM_RAG_SIMILAR_MIN_COSINE", 0.22)))

    if enhance_drivers_llm is None:
        enhance_drivers_llm = _truthy("SRM_AI_DRIVER_SUMMARY")
    drivers = extract_deterministic_drivers(row, max_n=max_d)
    raw_for_llm = [d["label"] for d in drivers]
    ai_summary: str | None = None
    if enhance_drivers_llm and drivers and azure_llm.llm_configured():
        try:
            ai_summary = azure_llm.summarize_drivers_agent(raw_for_llm, row)
        except Exception:
            logger.exception("summarize_drivers_agent failed")
            ai_summary = None

    sid = str(row.get("supplier_id") or "").strip()
    alerts = (
        srm_store.list_recent_alerts_for_supplier(
            srm_root, sid, limit=max_a, severities_high_only=True
        )
        if sid
        else []
    )
    similar = _similar_cases(srm_root, row, drivers, top_k=max_s, min_cosine=min_cos)
    root = compute_root_cause_contribution_pct(row, srm_root)
    contrib = root.get("contribution_pct") or {}

    tracked: list[dict[str, Any]] = []
    if sid:
        try:
            tracked = srm_store.list_tracked_alternates_for_focal(srm_root, sid, limit=12)
        except Exception:
            logger.debug("tracked alternates failed", exc_info=True)

    note = (
        "Operational and dependency from PO data and internal metrics. Financial and geopolitical scores "
        "from live overview when overview is built with live pillars. "
        "root_cause_contribution_pct is deterministic from configured pillar weights × scores — do not override with guesses. "
        "recent_alerts are HIGH/CRITICAL only (max {}). similar_cases meet min cosine similarity. "
        "tracked_alternate_preferences are user-accepted alternates stored in SQLite (focal → alternate) — prioritize them in sourcing recommendations.".format(
            max_a
        )
    )

    payload: dict[str, Any] = {
        "supplier_id": row.get("supplier_id"),
        "supplier_name": row.get("supplier_name"),
        "country": row.get("country"),
        "correlation_id": correlation_id,
        "risk_scores": {
            "operational": row.get("performance_risk_score"),
            "financial": row.get("financial_risk_score"),
            "geopolitical": row.get("geopolitical_risk_score"),
            "dependency": row.get("dependency_risk_score"),
            "overall": row.get("overall_risk_score"),
        },
        "risk_levels": {
            "operational": row.get("performance_risk_level") or "",
            "financial": row.get("financial_risk_level") or "",
            "geopolitical": row.get("geopolitical_risk_level") or "",
            "dependency": row.get("dependency_risk_level") or "",
            "overall": row.get("overall_risk_level") or "",
        },
        "drivers": drivers,
        "top_drivers": drivers,
        "raw_driver_labels": raw_for_llm,
        "ai_driver_summary": ai_summary,
        "recent_alerts": _recent_alerts_payload(alerts),
        "similar_cases": similar,
        "tracked_alternate_preferences": tracked,
        "root_cause_contribution_pct": contrib,
        "root_cause_full": root,
        "ai_input_limits": {
            "max_drivers": max_d,
            "max_recent_alerts": max_a,
            "max_similar_cases": max_s,
            "rag_min_cosine": min_cos,
            "alerts_severity_filter": "HIGH,CRITICAL",
        },
        "note": note,
    }
    if user_clarifications:
        payload["user_clarifications"] = user_clarifications
    return payload
