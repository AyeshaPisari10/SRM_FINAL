"""
Intent routing for natural-language requests → API actions (heuristics + optional LLM).
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_SUPPLIER_RE = re.compile(r"\b(V\d{3})\b", re.IGNORECASE)


def _extract_supplier_id(text: str) -> str | None:
    m = _SUPPLIER_RE.search(text)
    return m.group(1).upper() if m else None


def route_intent_rule_based(text: str) -> dict[str, Any]:
    """Fast path: no LLM. Returns intent + hints for the dashboard or API client."""
    raw = (text or "").strip()
    low = raw.lower()
    sid = _extract_supplier_id(raw)

    analyze_kw = (
        "analyze",
        "analysis",
        "recommend",
        "recommendation",
        "insight",
        "assess",
        "risk profile",
        "supplier risk",
    )
    methodology_kw = (
        "methodology",
        "formula",
        "weight",
        "how is",
        "how are",
        "calculated",
        "explain the score",
        "what is operational risk",
        "financial risk component",
    )

    if sid and any(k in low for k in analyze_kw):
        return {
            "intent": "supplier_analyze",
            "supplier_id": sid,
            "confidence": 0.85,
            "suggested_api": {"method": "POST", "path": "/api/ai/analyze", "body": {"supplier_id": sid}},
            "source": "rules",
        }

    if any(k in low for k in methodology_kw):
        return {
            "intent": "methodology_qa",
            "supplier_id": sid,
            "confidence": 0.8,
            "suggested_api": {"method": "POST", "path": "/api/ai/methodology_qa", "body": {"question": raw}},
            "source": "rules",
        }

    analytics_kw = (
        "how many alert",
        "alert count",
        "alert statistic",
        "portfolio summary",
        "average risk",
        "supplier count",
        "snapshot trend",
        "snapshot history",
        "rag chunk",
        "store health",
    )
    if any(k in low for k in analytics_kw):
        return {
            "intent": "analytics_chat",
            "supplier_id": sid,
            "confidence": 0.78,
            "suggested_api": {"method": "POST", "path": "/api/chat/analytics", "body": {"message": raw}},
            "source": "rules",
        }

    if sid:
        return {
            "intent": "supplier_analyze",
            "supplier_id": sid,
            "confidence": 0.55,
            "suggested_api": {"method": "POST", "path": "/api/ai/analyze", "body": {"supplier_id": sid}},
            "source": "rules",
        }

    return {
        "intent": "unknown",
        "supplier_id": None,
        "confidence": 0.2,
        "suggested_api": None,
        "source": "rules",
    }


def route_intent_llm(text: str) -> dict[str, Any] | None:
    """Optional Azure classification when rules are ambiguous."""
    from analytics import azure_llm

    if not azure_llm.llm_configured():
        return None
    system = (
        "Classify the user message for a supply risk app. "
        "Respond with JSON only: intent (supplier_analyze | methodology_qa | analytics_chat | unknown), "
        "supplier_id (string or null, format V### if mentioned), confidence (0-1 float). "
        "Use analytics_chat for counts, trends, portfolio summaries, or database/RAG health questions."
    )
    try:
        out = azure_llm.classify_intent_json(system, text.strip()[:2000])
    except Exception:
        logger.exception("route_intent_llm failed")
        return None
    intent = str(out.get("intent") or "unknown").lower()
    if intent not in ("supplier_analyze", "methodology_qa", "analytics_chat", "unknown"):
        intent = "unknown"
    sid = out.get("supplier_id")
    sid = str(sid).strip().upper() if sid else None
    if sid and not re.fullmatch(r"V\d{3}", sid, re.IGNORECASE):
        m = _SUPPLIER_RE.search(sid)
        sid = m.group(1).upper() if m else None
    try:
        conf = float(out.get("confidence", 0.5))
    except (TypeError, ValueError):
        conf = 0.5
    conf = max(0.0, min(1.0, conf))
    base = {"intent": intent, "supplier_id": sid, "confidence": conf, "source": "llm"}
    if intent == "supplier_analyze" and sid:
        base["suggested_api"] = {"method": "POST", "path": "/api/ai/analyze", "body": {"supplier_id": sid}}
    elif intent == "methodology_qa":
        base["suggested_api"] = {
            "method": "POST",
            "path": "/api/ai/methodology_qa",
            "body": {"question": text.strip()[:2000]},
        }
    elif intent == "analytics_chat":
        base["suggested_api"] = {
            "method": "POST",
            "path": "/api/chat/analytics",
            "body": {"message": text.strip()[:2000]},
        }
    else:
        base["suggested_api"] = None
    return base


def route_intent(text: str, *, use_llm_fallback: bool = True) -> dict[str, Any]:
    r = route_intent_rule_based(text)
    if r["intent"] != "unknown" or not use_llm_fallback:
        return r
    llm_r = route_intent_llm(text)
    if llm_r:
        return llm_r
    return r
