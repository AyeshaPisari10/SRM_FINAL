"""
LangGraph orchestrator — routes user questions through a graph of specialized nodes.

Chat graph:
  START → classify → (branch)
    ├─ "structured"  → run_structured_query → synthesize → END
    ├─ "methodology" → methodology_qa       → END
    └─ "general"     → general_llm_answer   → END

Standalone synthesizer (called by REST endpoints):
  synthesize_alternate_narrative  — per-supplier recommendations + business impact
  synthesize_risk_narrative       — pillar-level portfolio narrative
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from analytics import azure_llm, metrics_api, rag_store, srm_store
from analytics.nl_analytics import route_rules, route_llm, _format_summary

logger = logging.getLogger(__name__)

_meth_cache: str | None = None


def _load_methodology_blob(srm_root: Path) -> str:
    global _meth_cache
    if _meth_cache:
        return _meth_cache
    cfg = srm_root / "analytics" / "config" / "po_analytics_rules.json"
    proxy = srm_root / "analytics" / "config" / "financial_proxy_map.json"
    import json as _json
    parts: dict = {}
    if cfg.exists():
        with open(cfg) as f:
            parts["rules"] = _json.load(f)
    if proxy.exists():
        with open(proxy) as f:
            parts["financial_proxy"] = _json.load(f)
    _meth_cache = _json.dumps(parts, default=str, separators=(",", ":"))[:80000]
    return _meth_cache


class ChatState(TypedDict, total=False):
    message: str
    srm_root: str
    use_llm_fallback: bool
    route: str
    query: str | None
    params: dict[str, Any]
    source: str
    result: dict[str, Any] | None
    summary_text: str
    error: str | None
    get_overview: Callable[[], dict[str, Any]] | None


def classify_node(state: ChatState) -> ChatState:
    """Classify the user message into structured / methodology / general."""
    text = (state.get("message") or "").strip()
    if not text:
        return {**state, "route": "error", "error": "message is required"}

    q, params = route_rules(text)
    if q:
        return {**state, "route": "structured", "query": q, "params": params, "source": "rules"}

    use_llm = state.get("use_llm_fallback", True)
    lower = text.lower()
    # Do not let the LLM router turn narrative "summarize themes / portfolio …" into top_risk_suppliers etc.
    skip_llm_router = ("summarize" in lower or "summarise" in lower) and any(
        w in lower
        for w in (
            "theme",
            "themes",
            "narrative",
            "portfolio",
            "concentration",
            "obvious",
            "executive",
            "qualitative",
            "overview",
            "story",
        )
    )
    if use_llm and not skip_llm_router:
        q, params = route_llm(text)
        if q:
            return {**state, "route": "structured", "query": q, "params": params, "source": "llm"}

    import re as _re
    meth_patterns = (
        r"how is .* (calculated|computed|scored|built|derived)",
        r"how does .* (work|calculate|compute)",
        r"how are .* (calculated|computed|scored)",
        r"what (factors|metrics|inputs|signals|drivers) .* (feed|drive|determine)",
        r"methodology",
        r"formula",
        r"explain .* (how|methodology|calculation|scoring)",
        r"what weights",
        r"what .* bands",
        r"what score ranges",
        r"describe .* (lifecycle|process|algorithm)",
        r"where .* (config|codebase|defined)",
    )
    is_methodology = any(_re.search(pat, lower) for pat in meth_patterns)

    if is_methodology:
        return {**state, "route": "methodology", "source": "methodology"}

    # With LLM fallback off, only keyword rules + methodology (above) are allowed — no free-form general chat.
    if not use_llm:
        return {**state, "route": "error", "error": "no_matching_query", "source": "none"}

    return {**state, "route": "general", "source": "llm_general"}


def structured_query_node(state: ChatState) -> ChatState:
    """Run an allow-listed metrics query."""
    q = state.get("query")
    params = state.get("params") or {}
    srm_root = Path(state.get("srm_root") or ".")
    get_overview = state.get("get_overview")

    if not q:
        return {**state, "error": "No query resolved"}

    try:
        result = metrics_api.run_query(
            q, params, srm_root=srm_root, get_overview=get_overview or (lambda: {}),
        )
        summary = _format_summary(q, result)
        if q == "alternate_count_for_critical":
            nar = azure_llm.assistant_alternate_critical_narrative(
                user_message=str(state.get("message") or ""),
                critical_count=int(result.get("critical_supplier_count") or 0),
                supplier_ids=[str(x) for x in (result.get("supplier_ids") or [])],
            )
            if nar:
                summary = f"{nar}\n\n{summary}"
        return {**state, "result": result, "summary_text": summary}
    except Exception as e:
        logger.exception("Structured query failed: %s", q)
        return {**state, "error": str(e)}


def methodology_node(state: ChatState) -> ChatState:
    """Answer methodology questions using the LLM + optional RAG chunks."""
    text = state.get("message") or ""
    if not azure_llm.llm_configured():
        return {**state, "error": "Azure OpenAI not configured for methodology Q&A"}
    try:
        srm_root = Path(state.get("srm_root") or ".")
        meth_blob = _load_methodology_blob(srm_root)
        rag_meth: str | None = None
        if azure_llm.embeddings_configured() and rag_store.rag_chunk_count(srm_root) > 0:
            try:
                qemb = azure_llm.embed_texts([text[:1200]], batch_size=1)[0]
                hits = rag_store.rag_search(
                    srm_root,
                    qemb,
                    top_k=8,
                    sources=["methodology", "knowledge"],
                    min_cosine_similarity=0.18,
                )
                parts = [((h.get("body") or "")[:4500]) for h in hits[:8] if h.get("body")]
                rag_meth = "\n\n---\n\n".join(parts) if parts else None
            except Exception:
                logger.exception("methodology RAG retrieve failed")
                rag_meth = None
        answer_data = azure_llm.methodology_qa_agent(
            text,
            meth_blob,
            rag_methodology_chunks=rag_meth,
        )
        return {**state, "summary_text": answer_data.get("answer", "No answer.")}
    except Exception as e:
        logger.exception("Methodology QA failed")
        return {**state, "error": str(e)}


def general_llm_node(state: ChatState) -> ChatState:
    """Answer free-form questions using portfolio context + LLM."""
    text = state.get("message") or ""
    get_overview = state.get("get_overview")
    srm_root = Path(state.get("srm_root") or ".")

    if not azure_llm.llm_configured():
        return {
            **state,
            "error": "Azure OpenAI not configured. Free-form answers require LLM.",
        }

    context = _build_portfolio_context(get_overview, srm_root)
    system = (
        "You are a supply-chain risk analytics assistant. Answer the user's question using ONLY the portfolio "
        "and alert context below. Be specific, cite supplier IDs and scores. If the data doesn't contain the answer, say so.\n\n"
        f"--- CONTEXT ---\n{context}\n--- END ---"
    )
    try:
        answer = azure_llm.chat_completion(system, text[:4000])
        return {**state, "summary_text": answer}
    except Exception as e:
        logger.exception("General LLM answer failed")
        return {**state, "error": f"LLM error: {e}"}


def _build_portfolio_context(
    get_overview: Callable[[], dict[str, Any]] | None,
    srm_root: Path | None,
) -> str:
    if not get_overview:
        return "(no overview data)"
    try:
        ov = get_overview()
    except Exception:
        return "(overview error)"
    rows = ov.get("suppliers") or []
    if not rows:
        return "(empty portfolio)"

    n = len(rows)
    levels: dict[str, int] = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    score_sum, score_n = 0.0, 0
    top: list[tuple[float, str, str]] = []
    critical_rows: list[tuple[str, str, float | None]] = []

    for r in rows:
        lv = str(r.get("overall_risk_level") or "").upper()
        if lv in levels:
            levels[lv] += 1
        s = r.get("overall_risk_score")
        if s is not None:
            try:
                fv = float(s)
                if not math.isnan(fv):
                    score_sum += fv
                    score_n += 1
                    top.append((fv, str(r.get("supplier_id", "")), str(r.get("supplier_name", ""))))
            except (TypeError, ValueError):
                pass
        if lv == "CRITICAL":
            sid = str(r.get("supplier_id", ""))
            try:
                osv = float(s) if s is not None else None
            except (TypeError, ValueError):
                osv = None
            critical_rows.append((sid, str(r.get("supplier_name", "")), osv))

    avg = round(score_sum / score_n, 2) if score_n else None
    top.sort(key=lambda x: -x[0])
    critical_rows.sort(key=lambda x: -(x[2] or 0))

    lines = [
        f"Portfolio: {n} suppliers. Avg overall risk: {avg}. Level counts: {levels}.",
        "Highest overall risk (top 15):",
    ]
    for sc, sid, nm in top[:15]:
        lines.append(f"  {sid} ({nm}): overall={sc}")

    if critical_rows:
        lines.append(f"CRITICAL overall level ({len(critical_rows)} suppliers):")
        for sid, nm, sc in critical_rows[:40]:
            lines.append(f"  {sid} ({nm}): overall={sc}")

    pillar_keys = {
        "operational": "performance_risk_score",
        "financial": "financial_risk_score",
        "geopolitical": "geopolitical_risk_score",
        "dependency": "dependency_risk_score",
    }
    for label, k in pillar_keys.items():
        vals = []
        for r in rows:
            v = r.get(k)
            if v is not None:
                try:
                    fv = float(v)
                    if not math.isnan(fv):
                        vals.append(fv)
                except (TypeError, ValueError):
                    pass
        if vals:
            lines.append(f"{label} pillar avg: {round(sum(vals)/len(vals), 2)}")

    if srm_root:
        try:
            alerts = srm_store.list_alerts(
                srm_root,
                status="open",
                limit=200,
                severities=["critical"],
                exclude_alert_types=["MANUAL"],
            )
            lines.append(
                "Open CRITICAL AUTO alerts (supplier_id): "
                + ", ".join(str(a.get("supplier_id") or "") for a in alerts if a.get("supplier_id"))[:3500]
            )
        except Exception:
            logger.debug("chat: list_alerts failed", exc_info=True)

    return "\n".join(lines)


def route_after_classify(state: ChatState) -> str:
    r = state.get("route", "general")
    if r == "error":
        return END
    return r


def build_chat_graph() -> StateGraph:
    """Construct the LangGraph chat orchestrator."""
    g = StateGraph(ChatState)

    g.add_node("classify", classify_node)
    g.add_node("structured", structured_query_node)
    g.add_node("methodology", methodology_node)
    g.add_node("general", general_llm_node)

    g.set_entry_point("classify")

    g.add_conditional_edges(
        "classify",
        route_after_classify,
        {
            "structured": "structured",
            "methodology": "methodology",
            "general": "general",
            END: END,
        },
    )
    g.add_edge("structured", END)
    g.add_edge("methodology", END)
    g.add_edge("general", END)

    return g


_compiled_graph = None


def get_chat_graph():
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_chat_graph().compile()
    return _compiled_graph


def run_chat(
    message: str,
    *,
    srm_root: Path,
    get_overview: Callable[[], dict[str, Any]],
    use_llm_fallback: bool = True,
) -> dict[str, Any]:
    """Run the LangGraph chat orchestrator and return the result dict."""
    graph = get_chat_graph()
    initial: ChatState = {
        "message": message,
        "srm_root": str(srm_root),
        "use_llm_fallback": use_llm_fallback,
        "get_overview": get_overview,
    }
    result = graph.invoke(initial)
    out: dict[str, Any] = {}
    if result.get("error"):
        out["error"] = result["error"]
    if result.get("query"):
        out["query"] = result["query"]
        out["params"] = result.get("params", {})
    if result.get("result"):
        out["result"] = result["result"]
    if result.get("summary_text"):
        out["summary_text"] = result["summary_text"]
    out["source"] = result.get("source", "unknown")
    out["orchestrator"] = "langgraph"
    return out


# ---------------------------------------------------------------------------
# Response Synthesizer — reusable LLM agent for structured narratives
# ---------------------------------------------------------------------------

_SYNTH_SYSTEM_ALTERNATES = """\
You are a senior business strategist and Chief Procurement Advisor (Fortune-500 CPO office).
Given a focal supplier and its ranked alternates (batch + live risk where provided), produce a
JSON response with this exact structure:

{
  "overview": "<2-3 sentence executive summary of sourcing risk, open alerts context if any, and top recommendation>",
  "alternates": {
    "<supplier_id>": {
      "recommendation": "<1-2 sentence actionable recommendation>",
      "business_impact": "<1-2 sentence: continuity, revenue/cost exposure, risk delta vs focal>",
      "production_impact": "<1-2 sentence: what changes on the shop floor / lead time / SKU continuity if this alternate is qualified>",
      "suggested_actions": ["<action 1>", "<action 2>", "<action 3>"],
      "confidence_0_100": <integer 0-100 based on rank score, shared materials, live vs batch agreement>,
      "confidence_rationale": "<one sentence: why this confidence level>"
    }
  }
}

Rules:
- Use ONLY facts from the provided JSON. Never invent supplier IDs, scores, or countries.
- If focal_alerts is non-empty, reference severity and titles briefly in overview only — do not invent alert text.
- Quantify risk deltas when scores are present (e.g. "reduces overall risk by ~12 pts").
- production_impact must stay operational (output, lead time, qualification effort) — not financial advice.
- confidence_0_100: higher when more shared materials, lower alternate overall risk vs focal, and live/batch scores align.
- Actions must be concrete and time-bound (e.g. "Pilot lot within 30 days").
- Keep each text field concise.
"""

_SYNTH_SYSTEM_RISK = """\
You are a supply-chain risk analytics narrator for a CPO dashboard.
Given portfolio statistics for a risk pillar, produce a JSON response:

{
  "executive_summary": "<2-3 sentence summary of the pillar risk posture>",
  "key_findings": ["<finding 1>", "<finding 2>", "<finding 3>"],
  "recommendations": ["<recommendation 1>", "<recommendation 2>", "<recommendation 3>"],
  "risk_outlook": "<1 sentence forward-looking assessment>"
}

Rules:
- Ground every claim in the numbers provided.
- Be specific: cite supplier counts, score averages, level distributions.
- Recommendations should be actionable for procurement teams.
"""


def _confidence_0_100_alt(
    focal_score: Any,
    a: dict[str, Any],
) -> int:
    """Heuristic 0–100 from rank blend, shared materials, risk delta."""
    try:
        fs = float(focal_score) if focal_score is not None else 50.0
    except (TypeError, ValueError):
        fs = 50.0
    rank = float(a.get("pipeline_final_score") or a.get("rank_score") or 0.0)
    shared = int(a.get("shared_material_count") or 0)
    live = (a.get("live_risk") or {}) if isinstance(a.get("live_risk"), dict) else {}
    try:
        alt_ov = float(live.get("overall_risk_score")) if live.get("overall_risk_score") is not None else None
    except (TypeError, ValueError):
        alt_ov = None
    if alt_ov is None:
        try:
            alt_ov = float(a.get("batch_overall_risk_score")) if a.get("batch_overall_risk_score") is not None else None
        except (TypeError, ValueError):
            alt_ov = None
    base = int(round(40 + 55 * min(1.0, max(0.0, rank)) + min(15, shared * 2)))
    if alt_ov is not None and fs > alt_ov:
        base = min(100, base + 8)
    return max(0, min(100, base))


def synthesize_alternate_narrative(
    focal_id: str,
    focal_data: dict[str, Any],
    alternates: list[dict[str, Any]],
    focal_alerts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate rich narratives for alternate suppliers using the LLM synthesizer."""
    if not azure_llm.llm_configured():
        return _fallback_alternate_narrative(focal_id, focal_data, alternates, focal_alerts)

    payload: dict[str, Any] = {
        "focal_supplier_id": focal_id,
        "focal_overall_risk": focal_data.get("overall_risk_score"),
        "focal_risk_level": focal_data.get("overall_risk_level"),
        "focal_country": focal_data.get("country"),
        "focal_financial_risk_score": focal_data.get("financial_risk_score"),
        "focal_geopolitical_risk_score": focal_data.get("geopolitical_risk_score"),
        "focal_alerts": focal_alerts or [],
        "alternates": [],
    }
    for a in alternates[:10]:
        sid = str(a.get("supplier_id") or "")
        lr = a.get("live_risk") if isinstance(a.get("live_risk"), dict) else {}
        fin_n = lr.get("financial") if isinstance(lr.get("financial"), dict) else {}
        geo_n = lr.get("geopolitical") if isinstance(lr.get("geopolitical"), dict) else {}
        payload["alternates"].append({
            "supplier_id": sid,
            "supplier_name": a.get("supplier_name", ""),
            "pipeline_final_score": a.get("pipeline_final_score"),
            "rank_score": a.get("rank_score"),
            "shared_materials": a.get("shared_material_count"),
            "batch_overall_risk": a.get("batch_overall_risk_score"),
            "batch_financial_risk": a.get("financial_risk_score"),
            "batch_geopolitical_risk": a.get("geopolitical_risk_score"),
            "live_overall_risk": lr.get("overall_risk_score"),
            "live_financial_risk": fin_n.get("financial_risk_score"),
            "live_geopolitical_risk": geo_n.get("geopolitical_risk_score"),
            "country": a.get("country", ""),
        })

    try:
        result = azure_llm._chat_json(
            [
                {"role": "system", "content": _SYNTH_SYSTEM_ALTERNATES},
                {"role": "user", "content": json.dumps(payload, default=str)[:12000]},
            ],
            temperature=0.3,
        )
        overview = str(result.get("overview", "")).strip()
        alt_narratives = result.get("alternates", {})
        if not isinstance(alt_narratives, dict):
            alt_narratives = {}

        cleaned: dict[str, dict[str, Any]] = {}
        for k, v in alt_narratives.items():
            if isinstance(v, dict):
                sid_key = str(k)
                alt_row = next((x for x in alternates if str(x.get("supplier_id")) == sid_key), {})
                conf_llm = v.get("confidence_0_100")
                try:
                    conf_i = int(conf_llm) if conf_llm is not None else _confidence_0_100_alt(
                        focal_data.get("overall_risk_score"), alt_row,
                    )
                except (TypeError, ValueError):
                    conf_i = _confidence_0_100_alt(focal_data.get("overall_risk_score"), alt_row)
                conf_i = max(0, min(100, conf_i))
                cleaned[sid_key] = {
                    "recommendation": str(v.get("recommendation", ""))[:500],
                    "business_impact": str(v.get("business_impact", ""))[:500],
                    "production_impact": str(v.get("production_impact", ""))[:500],
                    "suggested_actions": [str(a)[:150] for a in (v.get("suggested_actions") or [])[:5]],
                    "confidence_0_100": conf_i,
                    "confidence_rationale": str(v.get("confidence_rationale", ""))[:300],
                }
        return {"overview": overview, "alternates": cleaned, "source": "llm_synthesizer"}
    except Exception as e:
        logger.exception("Alternate narrative synthesis failed")
        return _fallback_alternate_narrative(focal_id, focal_data, alternates, focal_alerts)


def _fallback_alternate_narrative(
    focal_id: str,
    focal_data: dict[str, Any],
    alternates: list[dict[str, Any]],
    focal_alerts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministic fallback when LLM is unavailable."""
    focal_score = focal_data.get("overall_risk_score")
    cleaned: dict[str, dict[str, Any]] = {}
    for a in alternates[:10]:
        sid = str(a.get("supplier_id") or "")
        shared = a.get("shared_material_count") or 0
        alt_score = (a.get("live_risk") or {}).get("overall_risk_score") if isinstance(a.get("live_risk"), dict) else None
        if alt_score is None:
            alt_score = a.get("batch_overall_risk_score")

        delta_text = ""
        if focal_score is not None and alt_score is not None:
            d = float(focal_score) - float(alt_score)
            delta_text = f"{'Reduces' if d > 0 else 'Increases'} overall risk by {abs(d):.1f} pts vs focal."

        actions = []
        if shared >= 2:
            actions.append(f"Qualify on {shared} shared materials within 45 days")
        else:
            actions.append("Confirm material compatibility and run sample order")
        actions.append("Conduct capacity and quality audit")
        actions.append("Negotiate dual-source framework agreement")

        prod = (
            f"Qualifying {sid} would add a second source for overlapping materials — expect qualification lead time "
            f"before production volumes shift."
        )
        conf = _confidence_0_100_alt(focal_score, a)

        cleaned[sid] = {
            "recommendation": f"Consider {sid} as alternate for {focal_id}. {delta_text}",
            "business_impact": delta_text or "Lower risk alternate can reduce supply disruption exposure.",
            "production_impact": prod,
            "suggested_actions": actions,
            "confidence_0_100": conf,
            "confidence_rationale": f"Based on {shared} shared material(s), pipeline rank, and risk delta vs focal.",
        }

    overview = f"Focal supplier {focal_id} is at elevated risk"
    if focal_score is not None:
        overview += f" (score: {focal_score:.1f})"
    if focal_alerts:
        overview += f". {len(focal_alerts)} open critical alert(s) reference this supplier."
    overview += f" {len(cleaned)} alternate(s) ranked with shared materials and live risk where available."

    return {"overview": overview, "alternates": cleaned, "source": "deterministic"}


def synthesize_risk_narrative(
    pillar: str,
    stats: dict[str, Any],
) -> dict[str, Any]:
    """Generate a rich narrative for a risk pillar using the LLM synthesizer."""
    if not azure_llm.llm_configured():
        return _fallback_risk_narrative(pillar, stats)

    payload = {"pillar": pillar, **stats}
    try:
        result = azure_llm._chat_json(
            [
                {"role": "system", "content": _SYNTH_SYSTEM_RISK},
                {"role": "user", "content": json.dumps(payload, default=str)[:8000]},
            ],
            temperature=0.3,
        )
        return {
            "executive_summary": str(result.get("executive_summary", ""))[:800],
            "key_findings": [str(f)[:200] for f in (result.get("key_findings") or [])[:5]],
            "recommendations": [str(r)[:200] for r in (result.get("recommendations") or [])[:5]],
            "risk_outlook": str(result.get("risk_outlook", ""))[:300],
            "source": "llm_synthesizer",
        }
    except Exception:
        logger.exception("Risk narrative synthesis failed for pillar=%s", pillar)
        return _fallback_risk_narrative(pillar, stats)


def _fallback_risk_narrative(pillar: str, stats: dict[str, Any]) -> dict[str, Any]:
    avg = stats.get("avg_score")
    total = stats.get("supplier_count", 0)
    levels = stats.get("levels", {})
    critical = levels.get("CRITICAL", 0)
    high = levels.get("HIGH", 0)

    summary = f"{pillar.title()} risk across {total} suppliers"
    if avg is not None:
        summary += f" averages {avg:.1f}/100."
    else:
        summary += "."
    if critical > 0:
        summary += f" {critical} supplier(s) are CRITICAL — immediate action required."

    findings = []
    if avg is not None:
        findings.append(f"Portfolio average {pillar} score: {avg:.1f}/100")
    if critical:
        findings.append(f"{critical} suppliers at CRITICAL level")
    if high:
        findings.append(f"{high} suppliers at HIGH level")

    recs = [
        f"Review {critical + high} HIGH/CRITICAL suppliers for mitigation plans" if (critical + high) else "Continue monitoring",
        "Schedule quarterly risk reviews",
        "Update contingency plans for top risk suppliers",
    ]

    return {
        "executive_summary": summary,
        "key_findings": findings,
        "recommendations": recs,
        "risk_outlook": f"{'Elevated' if (avg or 0) > 35 else 'Moderate' if (avg or 0) > 20 else 'Stable'} outlook — monitor trends.",
        "source": "deterministic",
    }
