"""
Azure OpenAI — supplier recommendation + critic, optional tool-calling (ReAct) path,
methodology Q&A (reference-grounded JSON), and intent classification.

Configure via environment (never commit secrets):
  AZURE_OPENAI_API_KEY
  AZURE_OPENAI_ENDPOINT    e.g. https://your-resource.openai.azure.com/
  AZURE_OPENAI_API_VERSION default 2024-12-01-preview
  AZURE_OPENAI_DEPLOYMENT  deployment name, e.g. gpt-4o
  AZURE_OPENAI_EMBEDDING_DEPLOYMENT  embedding deployment, e.g. text-embedding-3-small
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable, Iterator
from typing import Any

logger = logging.getLogger(__name__)


def critic_confidence_threshold() -> float:
    """Single source of truth for human-review gate (0–1 scale, default 0.6)."""
    raw = os.environ.get("SRM_CRITIC_CONFIDENCE_THRESHOLD", "0.6").strip()
    try:
        return max(0.0, min(1.0, float(raw)))
    except ValueError:
        return 0.6

SUPPLIER_RECOMMENDATION_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_supplier_risk_context",
            "description": "Load structured risk scores, levels, and drivers for one supplier from the SRM overview.",
            "parameters": {
                "type": "object",
                "properties": {"supplier_id": {"type": "string", "description": "Supplier id, e.g. V001"}},
                "required": ["supplier_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_methodology_reference",
            "description": "Load formulas, weights, and risk level bands used to compute scores.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_ranked_alternate_suppliers",
            "description": (
                "List suppliers that share materials with a focal supplier, ranked using batch/overview scores "
                "(lower risk and higher material overlap preferred). Does not call live market APIs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "supplier_id": {"type": "string", "description": "Focal supplier id"},
                    "limit": {"type": "integer", "description": "Max alternates to return (default 15, max 40)"},
                    "material_code": {"type": "string", "description": "Optional: restrict to one shared material"},
                },
                "required": ["supplier_id"],
            },
        },
    },
]


def _client():
    from openai import AzureOpenAI

    key = os.environ.get("AZURE_OPENAI_API_KEY", "").strip()
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").strip().rstrip("/")
    if not key or not endpoint:
        return None, "Set AZURE_OPENAI_API_KEY and AZURE_OPENAI_ENDPOINT"
    api_version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview").strip()
    return (
        AzureOpenAI(
            api_version=api_version,
            azure_endpoint=endpoint,
            api_key=key,
        ),
        None,
    )


def deployment_name() -> str:
    return os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o").strip() or "gpt-4o"


def embedding_deployment_name() -> str:
    return os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "").strip()


def embeddings_configured() -> bool:
    return llm_configured() and bool(embedding_deployment_name())


def llm_configured() -> bool:
    c, err = _client()
    return c is not None


def _safe_chat_completions_create(client: Any, **kwargs: Any) -> Any:
    """
    Call Azure OpenAI chat.completions.create with retries for SDK/Pydantic bugs
    (e.g. TypeError: argument 'by_alias': 'NoneType' object cannot be converted to 'PyBool')
    seen on some openai+pydantic combinations. Progressively drops optional kwargs.
    """
    chain: list[dict[str, Any]] = [dict(kwargs)]
    drop_rf = {k: v for k, v in kwargs.items() if k != "response_format"}
    if len(drop_rf) < len(kwargs):
        chain.append(drop_rf)
    drop_tools = {k: v for k, v in drop_rf.items() if k not in ("tools", "tool_choice")}
    if len(drop_tools) < len(drop_rf):
        chain.append(drop_tools)
    minimal: dict[str, Any] = {
        "model": kwargs["model"],
        "messages": kwargs["messages"],
    }
    if "temperature" in kwargs:
        minimal["temperature"] = kwargs["temperature"]
    if kwargs.get("stream"):
        minimal["stream"] = True
    if minimal not in chain:
        chain.append(minimal)

    last_err: Exception | None = None
    for att in chain:
        try:
            return client.chat.completions.create(**att)
        except Exception as e:
            last_err = e
            err_s = str(e).lower()
            if "by_alias" not in err_s and "pydantic" not in err_s:
                raise
            logger.warning("chat.completions.create retry after: %s", e)
            continue
    if last_err and ("by_alias" in str(last_err).lower() or "pydantic" in str(last_err).lower()):
        try:
            return _rest_azure_chat_completions(**chain[-1])
        except Exception as rest_e:
            logger.warning("Azure REST fallback failed: %s", rest_e)
    raise last_err if last_err else RuntimeError("chat.completions.create failed")


def _rest_azure_chat_completions(**kwargs: Any) -> Any:
    """
    Direct HTTPS call to Azure OpenAI chat completions when the openai SDK fails
    during request build (known pydantic/by_alias issues on some versions).
    """
    import requests
    from types import SimpleNamespace

    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").strip().rstrip("/")
    key = os.environ.get("AZURE_OPENAI_API_KEY", "").strip()
    if not endpoint or not key:
        raise RuntimeError("Azure endpoint/key missing for REST fallback")
    deployment = str(kwargs.get("model") or deployment_name())
    api_version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview").strip()
    url = f"{endpoint}/openai/deployments/{deployment}/chat/completions?api-version={api_version}"
    body: dict[str, Any] = {"messages": kwargs["messages"]}
    if "temperature" in kwargs:
        body["temperature"] = kwargs["temperature"]
    rf = kwargs.get("response_format")
    if rf:
        body["response_format"] = rf
    if kwargs.get("stream"):
        raise RuntimeError("REST fallback does not support stream=True")
    if kwargs.get("tools"):
        body["tools"] = kwargs["tools"]
    if kwargs.get("tool_choice"):
        body["tool_choice"] = kwargs["tool_choice"]
    r = requests.post(
        url,
        headers={"api-key": key, "Content-Type": "application/json"},
        json=body,
        timeout=180,
    )
    r.raise_for_status()
    data = r.json()
    content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _parse_json_object(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if m:
            return json.loads(m.group(0))
        raise


def _chat_json(messages: list[dict[str, Any]], *, temperature: float = 0.35) -> dict[str, Any]:
    client, err = _client()
    if not client:
        raise RuntimeError(err or "Azure OpenAI not configured")
    deployment = deployment_name()
    json_nudge = " Respond with a single JSON object only, no markdown fences or text outside JSON."
    resp = _safe_chat_completions_create(
        client,
        model=deployment,
        messages=messages,
        temperature=temperature,
        response_format={"type": "json_object"},
    )
    content = (resp.choices[0].message.content or "").strip()
    try:
        return _parse_json_object(content)
    except Exception:
        adj: list[dict[str, Any]] = list(messages)
        if adj and adj[-1].get("role") == "user":
            last = dict(adj[-1])
            last["content"] = str(last.get("content") or "") + json_nudge
            adj[-1] = last
        resp2 = _safe_chat_completions_create(
            client,
            model=deployment,
            messages=adj,
            temperature=temperature,
        )
        content2 = (resp2.choices[0].message.content or "").strip()
        return _parse_json_object(content2)


def classify_intent_json(system: str, user: str) -> dict[str, Any]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    return _chat_json(messages, temperature=0.05)


def chat_completion(system: str, user: str, *, temperature: float = 0.4) -> str:
    """Plain-text chat completion (no JSON mode)."""
    client, err = _client()
    if not client:
        raise RuntimeError(err or "Azure OpenAI not configured")
    deployment = deployment_name()
    resp = _safe_chat_completions_create(
        client,
        model=deployment,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=temperature,
    )
    return (resp.choices[0].message.content or "").strip()


def assistant_alternate_critical_narrative(
    *,
    user_message: str,
    critical_count: int,
    supplier_ids: list[str],
) -> str | None:
    """
    Short Azure prose after alternate_count_for_critical metrics (chat UX).
    """
    if not llm_configured():
        return None
    ids = ", ".join(supplier_ids[:20])
    system = (
        "You help busy supply-chain managers. Write 2–4 short sentences in plain English (no markdown tables). "
        "These suppliers are flagged overall CRITICAL in the portfolio risk model; explain briefly why considering "
        "alternate sources matters. Say that ranked backup options are evaluated per focal supplier in the app's "
        "Alternates panel. Use only the count and IDs provided — do not invent suppliers or numbers."
    )
    user = (
        f"User asked: {user_message[:400]}\n"
        f"Critical overall-risk suppliers in the alternate-sourcing pool: {critical_count}.\n"
        f"Supplier IDs: {ids or '(none listed)'}"
    )
    try:
        return chat_completion(system, user, temperature=0.35).strip()[:1800]
    except Exception:
        logger.exception("assistant_alternate_critical_narrative failed")
        return None


def chat_tool_loop(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    tool_handlers: dict[str, Callable[[dict[str, Any]], str]],
    *,
    max_rounds: int = 8,
    temperature: float = 0.35,
) -> str:
    """Multi-turn chat with Azure tool_calls until the model returns plain text (expected JSON)."""
    client, err = _client()
    if not client:
        raise RuntimeError(err or "Azure OpenAI not configured")
    deployment = deployment_name()
    msgs: list[dict[str, Any]] = [dict(m) for m in messages]

    def _serialize_tool_calls(tool_calls: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tc in tool_calls or []:
            fn = getattr(tc, "function", None)
            out.append(
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": getattr(fn, "name", "") or "",
                        "arguments": getattr(fn, "arguments", None) or "{}",
                    },
                }
            )
        return out

    last_text = ""
    for _ in range(max_rounds):
        resp = _safe_chat_completions_create(
            client,
            model=deployment,
            messages=msgs,
            tools=tools,
            tool_choice="auto",
            temperature=temperature,
        )
        choice = resp.choices[0]
        msg = choice.message
        if msg.tool_calls:
            entry: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content,
                "tool_calls": _serialize_tool_calls(msg.tool_calls),
            }
            msgs.append(entry)
            for tc in msg.tool_calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                handler = tool_handlers.get(name)
                payload = handler(args) if handler else json.dumps({"error": f"unknown tool {name}"})
                if len(payload) > 120_000:
                    payload = payload[:120_000] + "\n…(truncated)"
                msgs.append({"role": "tool", "tool_call_id": tc.id, "content": payload})
            continue
        last_text = (msg.content or "").strip()
        break
    return last_text


def recommendation_agent_react(
    supplier_id: str,
    tool_handlers: dict[str, Callable[[dict[str, Any]], str]],
    *,
    max_rounds: int = 8,
) -> dict[str, Any]:
    """
    Tool-assisted path: model may call get_supplier_risk_context, get_methodology_reference,
    and list_ranked_alternate_suppliers, then must return the same JSON object shape as recommendation_agent.
    """
    system = (
        "You are a supply risk analyst assistant. Use the tools to retrieve facts. "
        "You must NOT invent numeric scores. When you are ready to answer, respond with a single JSON object only "
        "(no markdown fences), keys: risk_summary (string), recommendations (array of strings), "
        "business_impact (string), monitoring_suggestions (array of strings), "
        "confidence_score (0-1), missing_data_flags (array of strings, optional), "
        "recommendation_options (array of {action, confidence}, optional, max 4)."
    )
    user = (
        f"Supplier id: {supplier_id}. Load this supplier's risk context, and use methodology only if you need "
        "to explain how a pillar is computed. Then produce the JSON report."
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    raw = chat_tool_loop(
        messages,
        SUPPLIER_RECOMMENDATION_TOOLS,
        tool_handlers,
        max_rounds=max_rounds,
        temperature=0.4,
    )
    if not raw:
        raise RuntimeError("react path returned empty content")
    out = _parse_json_object(raw)
    rs = str(out.get("risk_summary") or out.get("summary", ""))
    try:
        mconf = float(out.get("confidence_score", 0.65))
    except (TypeError, ValueError):
        mconf = 0.65
    mconf = max(0.0, min(1.0, mconf))
    rec_opts: list[dict[str, Any]] = []
    for o in (out.get("recommendation_options") or [])[:4]:
        if isinstance(o, dict):
            act = str(o.get("action") or "").strip()[:400]
            if act:
                try:
                    cf = float(o.get("confidence", 0.5))
                except (TypeError, ValueError):
                    cf = 0.5
                rec_opts.append({"action": act, "confidence": max(0.0, min(1.0, cf))})
    return {
        "risk_summary": rs,
        "summary": rs,
        "recommendations": list(out.get("recommendations") or []),
        "business_impact": str(out.get("business_impact", "")),
        "monitoring_suggestions": list(out.get("monitoring_suggestions") or []),
        "confidence_score": mconf,
        "missing_data_flags": list(out.get("missing_data_flags") or [])[:8],
        "recommendation_options": rec_opts,
    }


def methodology_qa_agent(
    question: str,
    methodology_json: str,
    *,
    rag_context: str | None = None,
    rag_methodology_chunks: str | None = None,
    rag_memory_chunks: str | None = None,
) -> dict[str, Any]:
    """
    Answer from methodology text. Prefer split RAG: methodology/knowledge vs decision/alert memory.
    If rag_methodology_chunks and/or rag_memory_chunks are set, reference_json uses labeled sections.
    Else rag_context or full methodology_json (truncated).
    """
    if rag_methodology_chunks or rag_memory_chunks:
        parts: list[str] = []
        if rag_methodology_chunks:
            parts.append("[Methodology Context]\n" + (rag_methodology_chunks or "")[:38000])
        if rag_memory_chunks:
            parts.append("[Similar Cases]\n" + (rag_memory_chunks or "")[:12000])
        ref = "\n\n".join(parts)[:45000]
    else:
        ref = (rag_context if rag_context else methodology_json)[:45000]
    system = (
        "You explain how supply risk scores are defined. Use ONLY the reference_json. "
        "Treat [Similar Cases] as past alert/decision examples, not as methodology definitions. "
        "If the reference does not contain the answer, say so explicitly. "
        "Respond with JSON only: answer (string), topics (array of short strings)."
    )
    user = json.dumps({"question": question.strip()[:4000], "reference_json": ref}, default=str)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    out = _chat_json(messages, temperature=0.2)
    return {
        "answer": str(out.get("answer", "")),
        "topics": list(out.get("topics") or []),
    }


def methodology_qa_answer_stream(
    question: str,
    reference_text: str,
) -> Iterator[str]:
    """Stream plain-text answer tokens (no JSON) for methodology-style Q&A."""
    client, err = _client()
    if not client:
        raise RuntimeError(err or "Azure OpenAI not configured")
    ref = reference_text[:45000]
    system = (
        "You explain how supply risk scores are defined. Use ONLY the reference material. "
        "If it does not contain the answer, say so. Reply in plain sentences (no JSON)."
    )
    user = f"Question: {question.strip()[:4000]}\n\nReference:\n{ref}"
    stream = _safe_chat_completions_create(
        client,
        model=deployment_name(),
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.25,
        stream=True,
    )
    for ev in stream:
        ch = ev.choices[0].delta.content
        if ch:
            yield ch


def embed_texts(texts: list[str], *, batch_size: int = 16) -> list[list[float]]:
    """Azure OpenAI embeddings for each string (order preserved)."""
    if not texts:
        return []
    client, err = _client()
    if not client:
        raise RuntimeError(err or "Azure OpenAI not configured")
    dep = embedding_deployment_name()
    if not dep:
        raise RuntimeError("Set AZURE_OPENAI_EMBEDDING_DEPLOYMENT for embeddings")
    out: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        resp = client.embeddings.create(model=dep, input=batch)
        ordered = sorted(resp.data, key=lambda d: d.index)
        out.extend([list(row.embedding) for row in ordered])
    return out


def build_driver_hints(row: dict[str, Any]) -> list[str]:
    """Short text drivers from component dicts (no raw PO)."""
    hints: list[str] = []
    perf = row.get("perf_components") or {}
    dep = row.get("dep_components") or {}
    if isinstance(perf, dict):
        for k, v in perf.items():
            if v is None:
                continue
            try:
                fv = float(v)
                if fv >= 40:
                    hints.append(f"{k}: {fv:.1f}/100")
            except (TypeError, ValueError):
                continue
    if isinstance(dep, dict):
        for k, v in dep.items():
            if v is None:
                continue
            try:
                fv = float(v)
                if fv >= 40:
                    hints.append(f"{k}: {fv:.1f}/100")
            except (TypeError, ValueError):
                continue
    return hints[:12]


def recommendation_agent(context: dict[str, Any]) -> dict[str, Any]:
    """
    Input: curated facts (risk_scores, drivers, recent_alerts, similar_cases, root_cause_contribution_pct).
    Output: standardized keys including risk_summary and model self-reported confidence_score (0-1).
    """
    system = (
        "You are a supply risk analyst assistant. Use ONLY the structured facts in user JSON. "
        "If tracked_alternate_preferences is non-empty, treat those alternate_supplier_id values as "
        "user-marked preferred alternates — mention them explicitly in recommendations when consistent with the scores. "
        "Do NOT invent numeric scores or supplier IDs. If data is missing, say so under missing_data_flags. "
        "Return JSON only with keys: "
        "risk_summary (string, same role as executive summary), "
        "recommendations (array of strings), "
        "business_impact (string), "
        "monitoring_suggestions (array of strings), "
        "confidence_score (number 0-1, your confidence that the text is faithful to the facts), "
        "missing_data_flags (array of short strings, optional), "
        "recommendation_options (array of objects {action: string, confidence: number 0-1}, max 4, optional "
        "— different plausible mitigations, all must be consistent with facts)."
    )
    user = json.dumps(context, indent=2, default=str)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    out = _chat_json(messages, temperature=0.4)
    rs = str(out.get("risk_summary") or out.get("summary", ""))
    try:
        mconf = float(out.get("confidence_score", 0.65))
    except (TypeError, ValueError):
        mconf = 0.65
    mconf = max(0.0, min(1.0, mconf))
    opts_raw = out.get("recommendation_options") or []
    rec_opts: list[dict[str, Any]] = []
    if isinstance(opts_raw, list):
        for o in opts_raw[:4]:
            if isinstance(o, dict):
                act = str(o.get("action") or o.get("label") or "").strip()[:400]
                if not act:
                    continue
                try:
                    cf = float(o.get("confidence", 0.5))
                except (TypeError, ValueError):
                    cf = 0.5
                rec_opts.append({"action": act, "confidence": max(0.0, min(1.0, cf))})
    return {
        "risk_summary": rs,
        "summary": rs,
        "recommendations": list(out.get("recommendations") or []),
        "business_impact": str(out.get("business_impact", "")),
        "monitoring_suggestions": list(out.get("monitoring_suggestions") or []),
        "confidence_score": mconf,
        "missing_data_flags": list(out.get("missing_data_flags") or [])[:8],
        "recommendation_options": rec_opts,
    }


def summarize_drivers_agent(raw_labels: list[str], row: dict[str, Any]) -> str:
    """Rephrase/prioritize ONLY the given driver lines — no new drivers or numbers."""
    system = (
        "You may ONLY rephrase and prioritize the exact driver strings provided in 'drivers'. "
        "Do NOT introduce new risk factors, suppliers, or numeric scores. "
        "JSON only: {\"summary\": string} max 400 chars."
    )
    user = json.dumps(
        {"drivers": raw_labels[:8], "supplier_id": row.get("supplier_id")},
        default=str,
    )
    out = _chat_json(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.2,
    )
    return str(out.get("summary", ""))[:600]


def critic_agent(draft: dict[str, Any], original_context: dict[str, Any]) -> dict[str, Any]:
    """
    Check draft against facts. Adds ai_status (READY | NEEDS_INPUT | APPROVED), suggestions, optional action options.
    """
    thresh = critic_confidence_threshold()
    system = (
        "You are a strict reviewer. Compare the draft recommendation to the original_facts JSON. "
        "Flag any claim not supported by facts, any wrong numbers, or hallucinated suppliers. "
        "List missing or weak data under missing_data (array of short strings). "
        "confidence_score is 0.0-1.0 (how safe to show users without human edit). "
        f"verdict must be ACCEPT if confidence >= {thresh} and no major issues, else REVIEW. "
        "Set ai_status: APPROVED if verdict ACCEPT and confidence >= "
        f"{thresh}; NEEDS_INPUT if confidence < {thresh} or requires_user_input; else READY. "
        "If confidence_score < "
        f"{thresh}, set requires_user_input true and provide 1-3 clarification_questions and 2-5 options "
        "{{\"id\": string, \"label\": string}}. "
        "Add suggestions (array of short risk-aware mitigation hints grounded in facts). "
        "Optionally add recommendation_options (array of {{\"action\": string, \"confidence\": 0-1}}) for distinct next steps. "
        "Always set next_best_action (one short imperative string, e.g. 'Fetch latest financial data for this supplier') "
        "and priority: one of HIGH, MEDIUM, LOW based on risk/materiality. "
        "Respond with JSON only: confidence_score, issues, verdict, requires_user_input, "
        "clarification_questions, options, suggestions, recommendation_options, missing_data, ai_status, "
        "next_best_action, priority."
    )
    payload = {"draft": draft, "original_facts": original_context}
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, default=str)},
    ]
    out = _chat_json(messages, temperature=0.2)
    conf = out.get("confidence_score", 0.0)
    try:
        conf = float(conf)
    except (TypeError, ValueError):
        conf = 0.0
    conf = max(0.0, min(1.0, conf))
    issues = list(out.get("issues") or [])
    verdict = str(out.get("verdict", "REVIEW")).upper()
    if verdict not in ("ACCEPT", "REVIEW"):
        verdict = "REVIEW" if conf < thresh else "ACCEPT"
    req = out.get("requires_user_input")
    if isinstance(req, bool):
        requires_user_input = req
    else:
        requires_user_input = conf < thresh
    questions = [str(q) for q in (out.get("clarification_questions") or []) if str(q).strip()][:5]
    options_raw = out.get("options") or []
    options: list[dict[str, str]] = []
    if isinstance(options_raw, list):
        for o in options_raw[:8]:
            if isinstance(o, dict):
                oid = str(o.get("id") or "").strip() or f"opt_{len(options)}"
                lab = str(o.get("label") or o.get("text") or "").strip()[:240]
                if lab:
                    options.append({"id": oid, "label": lab})
    if requires_user_input and not questions:
        questions = [
            "Which mitigation priority best matches your program goals?",
            "Is live financial/geo refresh required before acting on this supplier?",
        ]
    if requires_user_input and not options:
        options = [
            {"id": "pillar_ops", "label": "Prioritize operational / delivery performance"},
            {"id": "pillar_fin", "label": "Prioritize financial stability"},
            {"id": "pillar_geo", "label": "Prioritize geopolitical / location risk"},
            {"id": "pillar_dep", "label": "Prioritize dependency / single-source exposure"},
        ]
    suggestions = [str(s) for s in (out.get("suggestions") or []) if str(s).strip()][:8]
    missing_data = [str(s) for s in (out.get("missing_data") or []) if str(s).strip()][:8]
    if not missing_data and issues:
        missing_data = issues[:3]
    rec_opt_raw = out.get("recommendation_options") or []
    recommendation_options: list[dict[str, Any]] = []
    if isinstance(rec_opt_raw, list):
        for o in rec_opt_raw[:5]:
            if isinstance(o, dict):
                act = str(o.get("action") or "").strip()[:400]
                if not act:
                    continue
                try:
                    cf = float(o.get("confidence", 0.5))
                except (TypeError, ValueError):
                    cf = 0.5
                recommendation_options.append({"action": act, "confidence": max(0.0, min(1.0, cf))})
    ai_status = str(out.get("ai_status") or "").strip().upper()
    if ai_status not in ("READY", "NEEDS_INPUT", "APPROVED"):
        if verdict == "ACCEPT" and conf >= thresh and not requires_user_input:
            ai_status = "APPROVED"
        elif requires_user_input or conf < thresh:
            ai_status = "NEEDS_INPUT"
        else:
            ai_status = "READY"
    nba = str(out.get("next_best_action") or "").strip()[:400]
    if not nba:
        if missing_data:
            nba = f"Address data gap: {missing_data[0][:120]}"
        elif suggestions:
            nba = suggestions[0][:400]
        elif recommendation_options:
            nba = str(recommendation_options[0].get("action") or "")[:400]
        else:
            nba = "Review the draft recommendation with a category owner before execution."
    pri = str(out.get("priority") or "").strip().upper()
    if pri not in ("HIGH", "MEDIUM", "LOW"):
        pri = "HIGH" if conf < thresh or requires_user_input else "MEDIUM"
    return {
        "confidence_score": conf,
        "issues": issues,
        "verdict": verdict,
        "requires_user_input": requires_user_input,
        "clarification_questions": questions,
        "options": options,
        "suggestions": suggestions,
        "recommendation_options": recommendation_options,
        "missing_data": missing_data,
        "ai_status": ai_status,
        "next_best_action": nba,
        "priority": pri,
    }


def alternates_reasoning_agent(
    focal_supplier_id: str,
    selected_supplier_id: str,
    comparison: dict[str, Any],
) -> dict[str, Any]:
    """
    Explain ranking using ONLY the structured comparison object (supplier_id -> facts).
    selected_supplier_id is rank #1 per deterministic pipeline score.
    """
    system = (
        "You explain alternate sourcing options using ONLY the comparison JSON. "
        "The selected_supplier is the top-ranked alternate from the system (do not change it). "
        "Compare suppliers only using fields present under comparison — do not invent IDs, scores, or materials. "
        "Return JSON only: reasoning (string, max 1000 chars), caveats (array, max 5 short strings)."
    )
    user = json.dumps(
        {
            "focal_supplier_id": focal_supplier_id,
            "selected_supplier": selected_supplier_id,
            "comparison": comparison,
        },
        default=str,
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user[:12000]}]
    out = _chat_json(messages, temperature=0.35)
    return {
        "reasoning": str(out.get("reasoning", ""))[:1200],
        "caveats": list(out.get("caveats") or [])[:5],
        "selected_supplier": selected_supplier_id,
    }


def alternate_business_impact_narratives(
    focal_supplier_id: str,
    rows: list[dict[str, Any]],
    *,
    temperature: float = 0.35,
) -> dict[str, Any]:
    """
    One strategist sentence per alternate. ``rows`` items should include supplier_id and numeric facts only.

    Returns ``{"narratives": {alt_id: text}}`` or ``{"error": "..."}``.
    """
    if not llm_configured():
        return {"error": "Azure OpenAI not configured (AZURE_OPENAI_API_KEY / ENDPOINT / DEPLOYMENT)"}
    if not rows:
        return {"narratives": {}}
    system = (
        "You are a senior business strategist advising a Fortune-500 CPO on supply chain risk mitigation. "
        "For each alternate supplier in the JSON, produce:\n"
        "  1. 'narrative' — one concise sentence (max 220 chars) on the business impact of diversifying from the "
        "focal supplier to this alternate: continuity uplift, risk delta vs the focal's score, and qualification "
        "effort implied by shared-material coverage. Ground every claim in the numbers provided.\n"
        "  2. 'suggested_actions' — an array of 2-3 short imperative strings (max 80 chars each): concrete next "
        "steps the procurement team should take (e.g. 'Run on-site quality audit within 30 days', "
        "'Negotiate dual-source contract for shared materials').\n"
        "Use ONLY facts in the JSON — never invent metrics, IDs, or supplier names.\n"
        'Return JSON only: {"narratives": {"<supplier_id>": {"narrative": "...", "suggested_actions": ["...", ...]}, ...}}'
    )
    user = json.dumps(
        {"focal_supplier_id": focal_supplier_id, "alternates": rows[:15]},
        default=str,
    )
    try:
        out = _chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user[:14000]}],
            temperature=temperature,
        )
        narr = out.get("narratives")
        if not isinstance(narr, dict):
            return {"error": "LLM returned invalid shape (expected narratives object)"}
        cleaned: dict[str, Any] = {}
        for k, v in narr.items():
            key = str(k).strip()
            if isinstance(v, dict):
                cleaned[key] = {
                    "narrative": str(v.get("narrative", "")).strip()[:500],
                    "suggested_actions": [str(a).strip()[:120] for a in (v.get("suggested_actions") or [])[:5]],
                }
            else:
                cleaned[key] = {"narrative": str(v).strip()[:500], "suggested_actions": []}
        return {"narratives": cleaned}
    except Exception as e:
        logger.exception("alternate_business_impact_narratives failed")
        return {"error": str(e)}


def portfolio_summary_agent(portfolio_facts: dict[str, Any]) -> dict[str, Any]:
    """
    Single LLM call over pre-aggregated portfolio JSON (bounded supplier list).
    Output: executive_summary, key_themes[], suggested_focus[], data_gaps[].
    """
    system = (
        "You summarize a supply risk PORTFOLIO using ONLY the JSON facts provided. "
        "Do NOT invent supplier IDs, scores, or countries. If the facts omit something, list it under data_gaps. "
        "Keep executive_summary under 900 characters. "
        "Return JSON only: executive_summary (string), key_themes (array, max 6 strings), "
        "suggested_focus (array, max 5 strings), data_gaps (array of short strings)."
    )
    blob = json.dumps(portfolio_facts, indent=2, default=str)
    if len(blob) > 120_000:
        blob = blob[:120_000] + "\n…(truncated)"
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": blob},
    ]
    out = _chat_json(messages, temperature=0.35)
    return {
        "executive_summary": str(out.get("executive_summary", ""))[:1200],
        "key_themes": list(out.get("key_themes") or [])[:6],
        "suggested_focus": list(out.get("suggested_focus") or [])[:5],
        "data_gaps": list(out.get("data_gaps") or [])[:8],
    }
