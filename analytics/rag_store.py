"""
SQLite-backed RAG chunk store with embedding blobs (float32). Cosine search in-process.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from analytics.srm_store import db_path

logger = logging.getLogger(__name__)
_lock = threading.Lock()

# Relative weight on cosine similarity at retrieval (decision = 1.0; alert-only lower).
DEFAULT_SOURCE_WEIGHTS: dict[str, float] = {
    "decision_memory": 1.0,
    "alert_decisions": 1.0,
    "alert_memory": 0.3,
    "methodology": 1.0,
    "knowledge": 1.0,
}

_MEMORY_SOURCES_RECENCY = frozenset({"decision_memory", "alert_decisions", "alert_memory"})


def _recency_enabled() -> bool:
    return os.environ.get("SRM_RAG_RECENCY_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")


def _recency_blend_weights() -> tuple[float, float]:
    try:
        ws = float(os.environ.get("SRM_RAG_RECENCY_BLEND_SIM", "0.7") or 0.7)
        wt = float(os.environ.get("SRM_RAG_RECENCY_BLEND_TIME", "0.3") or 0.3)
    except ValueError:
        ws, wt = 0.7, 0.3
    t = ws + wt
    if t <= 0:
        return 0.7, 0.3
    return ws / t, wt / t


def _recency_weight_from_iso(created_at: str | None) -> float:
    if not created_at:
        return 0.45
    try:
        s = str(created_at).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
        return max(0.12, min(1.0, 1.0 / (1.0 + age_days / 40.0)))
    except Exception:
        return 0.45


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def rag_chunk_count(srm_root: Path) -> int:
    path = db_path(srm_root)
    if not path.exists():
        return 0
    with _lock:
        conn = _connect(path)
        try:
            cur = conn.execute("SELECT COUNT(*) AS c FROM rag_chunks")
            return int(cur.fetchone()["c"])
        except sqlite3.OperationalError:
            return 0
        finally:
            conn.close()


def rag_clear_source(srm_root: Path, source: str) -> None:
    path = db_path(srm_root)
    with _lock:
        conn = _connect(path)
        try:
            conn.execute("DELETE FROM rag_chunks WHERE source = ?", (source,))
            conn.commit()
        finally:
            conn.close()


def rag_upsert_chunk(
    srm_root: Path,
    source: str,
    chunk_key: str,
    body: str,
    embedding: list[float],
) -> None:
    """Insert or replace one chunk (same source+chunk_key)."""
    path = db_path(srm_root)
    now = _utc_now()
    arr = np.asarray(embedding, dtype=np.float32).ravel()
    if arr.size == 0:
        return
    blob = arr.tobytes()
    with _lock:
        conn = _connect(path)
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO rag_chunks (source, chunk_key, body, embedding, dim, created_at)
                VALUES (?,?,?,?,?,?)
                """,
                (source, chunk_key, body, blob, int(arr.size), now),
            )
            conn.commit()
        finally:
            conn.close()


def rag_replace_chunks(
    srm_root: Path,
    source: str,
    items: list[tuple[str, str, list[float]]],
) -> int:
    """
    Replace all chunks for ``source`` with new rows.
    Each item: (chunk_key, body, embedding vector).
    """
    path = db_path(srm_root)
    now = _utc_now()
    with _lock:
        conn = _connect(path)
        try:
            conn.execute("DELETE FROM rag_chunks WHERE source = ?", (source,))
            for key, body, emb in items:
                arr = np.asarray(emb, dtype=np.float32).ravel()
                if arr.size == 0:
                    continue
                blob = arr.tobytes()
                conn.execute(
                    """
                    INSERT INTO rag_chunks (source, chunk_key, body, embedding, dim, created_at)
                    VALUES (?,?,?,?,?,?)
                    """,
                    (source, key, body, blob, int(arr.size), now),
                )
            conn.commit()
        finally:
            conn.close()
    return len(items)


def _weight_for_source(src: str, source_weights: dict[str, float] | None) -> float:
    if source_weights and src in source_weights:
        return float(source_weights[src])
    return float(DEFAULT_SOURCE_WEIGHTS.get(src, 1.0))


def rag_search(
    srm_root: Path,
    query_embedding: list[float],
    *,
    top_k: int = 8,
    sources: list[str] | None = None,
    source_weights: dict[str, float] | None = None,
    apply_memory_weighting: bool = False,
    min_cosine_similarity: float | None = None,
) -> list[dict[str, Any]]:
    q = np.asarray(query_embedding, dtype=np.float32).ravel()
    nq = np.linalg.norm(q)
    if nq > 0:
        q = q / nq
    path = db_path(srm_root)
    if not path.exists():
        return []
    with _lock:
        conn = _connect(path)
        try:
            if sources:
                placeholders = ",".join("?" * len(sources))
                cur = conn.execute(
                    f"SELECT source, chunk_key, body, embedding, dim, created_at FROM rag_chunks WHERE source IN ({placeholders})",
                    tuple(sources),
                )
            else:
                cur = conn.execute("SELECT source, chunk_key, body, embedding, dim, created_at FROM rag_chunks")
            rows = cur.fetchall()
        finally:
            conn.close()

    min_cos = min_cosine_similarity
    if min_cos is not None:
        try:
            min_cos = float(min_cos)
        except (TypeError, ValueError):
            min_cos = None
    scored: list[tuple[float, float, str, str, str, float | None]] = []
    for r in rows:
        dim = int(r["dim"])
        vec = np.frombuffer(bytes(r["embedding"]), dtype=np.float32)
        if vec.size != dim:
            continue
        nv = np.linalg.norm(vec)
        if nv > 0:
            vec = vec / nv
        cos_sim = float(np.dot(q, vec))
        if min_cos is not None and cos_sim < min_cos:
            continue
        src = str(r["source"])
        w = _weight_for_source(src, source_weights if apply_memory_weighting or source_weights else None)
        if apply_memory_weighting and not source_weights:
            w = _weight_for_source(src, DEFAULT_SOURCE_WEIGHTS)
        base = min(1.0, cos_sim * w) if apply_memory_weighting or source_weights else cos_sim
        rec_val: float | None = None
        final = base
        if _recency_enabled() and src in _MEMORY_SOURCES_RECENCY:
            ca = r["created_at"] if "created_at" in r.keys() else None
            rec_val = _recency_weight_from_iso(str(ca) if ca is not None else None)
            ws, wt = _recency_blend_weights()
            final = min(1.0, ws * base + wt * rec_val)
        scored.append((final, cos_sim, src, str(r["chunk_key"]), str(r["body"]), rec_val))
    scored.sort(key=lambda x: -x[0])
    out: list[dict[str, Any]] = []
    for final, cos_sim, src, key, body, rec_val in scored[:top_k]:
        item: dict[str, Any] = {
            "score": final,
            "cosine_similarity": round(cos_sim, 6),
            "source": src,
            "chunk_key": key,
            "body": body,
        }
        if rec_val is not None:
            item["recency_weight"] = round(rec_val, 4)
        out.append(item)
    return out
