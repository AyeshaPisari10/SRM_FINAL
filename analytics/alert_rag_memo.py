"""
Embed alert and alert-decision summaries into RAG for similar-case retrieval.

- decision_memory: structured decision summaries (boosted at retrieval).
- alert_memory: alert-only rows (lower retrieval weight).

Enable decisions: SRM_RAG_MEMORIZE_DECISIONS=1
Enable AUTO alert-at-create: SRM_RAG_MEMORIZE_ALERTS=0 (default off — noisy).
MANUAL (user-flag) alerts are embedded when Azure embeddings are configured, for assistant retrieval only.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from analytics import azure_llm, rag_store

logger = logging.getLogger(__name__)

SOURCE_DECISION = "decision_memory"
SOURCE_ALERT = "alert_memory"
# Legacy chunks may still use this source name; weighted same as decision_memory in rag_store.
SOURCE_LEGACY = "alert_decisions"


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def infer_issue_tags(text: str) -> list[str]:
    t = (text or "").lower()
    tags: list[str] = []
    if any(x in t for x in ("weather", "storm", "flood", "drought", "hurricane", "typhoon", "climate")):
        tags.append("weather_issue")
    if any(x in t for x in ("financial", "liquidity", "debt", "bankrupt", "credit", "margin", "stock", "earnings")):
        tags.append("financial_issue")
    if any(x in t for x in ("delay", "late", "lead time", "delivery", "fill rate", "backorder")):
        tags.append("delay_issue")
    return list(dict.fromkeys(tags))


def build_structured_memory_body(
    *,
    problem: str,
    action: str,
    outcome: str,
    tags: list[str],
    status: str,
    extra_lines: list[str] | None = None,
) -> str:
    tag_str = ", ".join(tags) if tags else "none"
    lines = [
        "Problem:",
        problem.strip()[:2000],
        "",
        "Action:",
        action.strip()[:2000],
        "",
        "Outcome:",
        outcome.strip()[:2000],
        "",
        f"Tags: {tag_str}",
        f"Status: {status.strip()[:64]}",
    ]
    if extra_lines:
        lines.extend(["", *extra_lines[:20]])
    return "\n".join(lines)


def build_redacted_body(
    alert: dict[str, Any],
    *,
    decision: str,
    action_taken: str | None,
    outcome: str | None,
    decided_by: str | None,
    decision_row_id: int,
    decided_at: str,
) -> str:
    title = str(alert.get("title") or "").strip()[:500]
    at = str(alert.get("alert_type") or "").strip()
    sid = str(alert.get("supplier_id") or "").strip() or "none"
    sev = str(alert.get("severity") or "").strip()
    blob = f"{title} {at} {sev}"
    tags = infer_issue_tags(blob)
    action = " ".join(
        x for x in (decision, action_taken or "", decided_by or "") if x
    ).strip() or decision
    oc = (outcome or "").strip() or "recorded"
    return build_structured_memory_body(
        problem=f"SRM alert ({at}) severity={sev} supplier_id={sid} title={title[:240]}",
        action=action[:800],
        outcome=oc[:800],
        tags=tags,
        status="resolved",
        extra_lines=[f"decided_at={decided_at}", f"decision_id={decision_row_id}"],
    )


def build_alert_only_body(alert: dict[str, Any]) -> str:
    title = str(alert.get("title") or "").strip()[:500]
    body = str(alert.get("body") or "").strip()[:800]
    at = str(alert.get("alert_type") or "").strip()
    sid = str(alert.get("supplier_id") or "").strip() or "none"
    sev = str(alert.get("severity") or "").strip()
    tags = infer_issue_tags(f"{title} {body}")
    return build_structured_memory_body(
        problem=f"{title}" + (f" — {body[:400]}" if body else ""),
        action="Pending triage",
        outcome="Pending",
        tags=tags,
        status="pending",
        extra_lines=[f"alert_type={at}", f"supplier_id={sid}", f"severity={sev}"],
    )


def try_memorize_alert(
    srm_root: Path,
    alert: dict[str, Any],
) -> dict[str, Any]:
    at = str(alert.get("alert_type") or "").strip().upper()
    if at == "MANUAL":
        # User flags: always try to embed for assistant / similar-case retrieval (not shown in alerts UI).
        if not azure_llm.embeddings_configured():
            return {"skipped": True, "reason": "embeddings not configured"}
    else:
        if not _truthy("SRM_RAG_MEMORIZE_ALERTS"):
            return {"skipped": True, "reason": "SRM_RAG_MEMORIZE_ALERTS off"}
        sev = str(alert.get("severity") or "").strip().upper()
        if sev not in ("HIGH", "CRITICAL"):
            return {"skipped": True, "reason": "only HIGH/CRITICAL AUTO alerts are embedded as alert_memory"}
        if not azure_llm.embeddings_configured():
            return {"skipped": True, "reason": "embeddings not configured"}
    pub = str(alert.get("public_id") or "").strip() or str(alert.get("id"))
    chunk_key = f"alert:{pub}"
    body = build_alert_only_body(alert)
    try:
        emb = azure_llm.embed_texts([body], batch_size=1)[0]
        rag_store.rag_upsert_chunk(srm_root, SOURCE_ALERT, chunk_key, body, emb)
    except Exception:
        logger.exception("alert RAG memorize failed")
        return {"error": "embed_or_write_failed"}
    return {"ok": True, "source": SOURCE_ALERT, "chunk_key": chunk_key}


def try_memorize_decision(
    srm_root: Path,
    alert: dict[str, Any],
    *,
    decision_row_id: int,
    decided_at: str,
    decision: str,
    action_taken: str | None,
    outcome: str | None,
    decided_by: str | None,
) -> dict[str, Any]:
    if not _truthy("SRM_RAG_MEMORIZE_DECISIONS"):
        return {"skipped": True, "reason": "SRM_RAG_MEMORIZE_DECISIONS off"}
    if not azure_llm.embeddings_configured():
        return {"skipped": True, "reason": "embeddings not configured"}
    body = build_redacted_body(
        alert,
        decision=decision,
        action_taken=action_taken,
        outcome=outcome,
        decided_by=decided_by,
        decision_row_id=decision_row_id,
        decided_at=decided_at,
    )
    pub = str(alert.get("public_id") or "").strip() or str(alert.get("id"))
    chunk_key = f"{pub}:{decision_row_id}"
    try:
        emb = azure_llm.embed_texts([body], batch_size=1)[0]
        rag_store.rag_upsert_chunk(srm_root, SOURCE_DECISION, chunk_key, body, emb)
        # Legacy source for older RAG filters
        rag_store.rag_upsert_chunk(srm_root, SOURCE_LEGACY, chunk_key, body, emb)
    except Exception:
        logger.exception("alert decision RAG memorize failed")
        return {"error": "embed_or_write_failed"}
    return {"ok": True, "source": SOURCE_DECISION, "chunk_key": chunk_key}
