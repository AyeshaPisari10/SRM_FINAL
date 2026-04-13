"""
Build text chunks from methodology JSON and optional markdown files for RAG ingest.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

MAX_CHUNK = 900
OVERLAP = 120


def _window_text(text: str, *, max_len: int, overlap: int) -> list[str]:
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_len, len(text))
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(0, end - overlap)
    return chunks


def _flatten_dict(obj: Any, prefix: str = "") -> list[str]:
    """Turn nested dict/list into labeled lines for chunking."""
    lines: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            lines.extend(_flatten_dict(v, p))
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:200]):
            p = f"{prefix}[{i}]"
            lines.extend(_flatten_dict(v, p))
    else:
        lines.append(f"{prefix}: {obj}")
    return lines


def chunks_from_methodology(methodology: dict[str, Any], *, source_prefix: str = "methodology") -> list[tuple[str, str]]:
    """Return list of (chunk_key, body)."""
    raw_lines = _flatten_dict(methodology)
    big = "\n".join(raw_lines)
    parts = _window_text(big, max_len=MAX_CHUNK, overlap=OVERLAP)
    return [(f"{source_prefix}_{i:04d}", p) for i, p in enumerate(parts)]


def chunks_from_markdown_files(directory: Path, *, source: str = "knowledge") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        text = re.sub(r"\r\n", "\n", text)
        base = path.stem
        for i, part in enumerate(_window_text(text, max_len=MAX_CHUNK, overlap=OVERLAP)):
            out.append((f"{source}_{base}_{i:04d}", f"[{path.name}]\n{part}"))
    return out


def build_all_chunks(
    methodology: dict[str, Any],
    knowledge_dir: Path | None,
) -> list[tuple[str, str, str]]:
    """
    (source, chunk_key, body) for ingest — source groups replace independently.
    """
    triples: list[tuple[str, str, str]] = []
    for key, body in chunks_from_methodology(methodology):
        triples.append(("methodology", key, body))
    if knowledge_dir:
        for key, body in chunks_from_markdown_files(knowledge_dir):
            triples.append(("knowledge", key, body))
    return triples
