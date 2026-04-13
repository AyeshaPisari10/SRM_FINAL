"""
Evaluate declarative rules from config against aggregate tables.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

_OPS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}


def _check(when: dict[str, Any], row: pd.Series) -> bool:
    field = when["field"]
    op = when["op"]
    val = when["value"]
    if field not in row.index:
        return False
    a = row[field]
    if pd.isna(a):
        return False
    fn = _OPS.get(op)
    if fn is None:
        raise ValueError(f"Unsupported rule op: {op}")
    try:
        return bool(fn(float(a), float(val)))
    except (TypeError, ValueError):
        return fn(a, val)


def _render(msg: str, row: pd.Series) -> str:
    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in row.index:
            return ""
        v = row[key]
        if pd.isna(v):
            return ""
        return str(v)

    return re.sub(r"\{\{\s*([^}]+?)\s*\}\}", repl, msg)


def _json_safe(v: Any) -> Any:
    if pd.isna(v):
        return None
    if isinstance(v, (np.integer, np.floating)):
        return v.item()
    return v


def evaluate_rules(
    tables: dict[str, pd.DataFrame],
    rules: list[dict[str, Any]],
    profile_group_by: dict[str, list[str]],
) -> list[dict[str, Any]]:
    fired: list[dict[str, Any]] = []
    for rule in rules:
        pid = rule["profile"]
        if pid not in tables:
            logger.warning("Rule %s references unknown profile %s", rule["id"], pid)
            continue
        df = tables[pid]
        when = rule["when"]
        gb = profile_group_by.get(pid, [])
        for idx, row in df.iterrows():
            if not _check(when, row):
                continue
            key_vals = {k: _json_safe(row[k]) for k in gb if k in row.index}
            fired.append(
                {
                    "rule_id": rule["id"],
                    "severity": rule["severity"],
                    "profile": pid,
                    "row_index": int(idx) if isinstance(idx, (int, np.integer)) else str(idx),
                    "message": _render(rule["message"], row),
                    "group_key": key_vals,
                }
            )
    logger.info("Rules evaluated: %s firings", len(fired))
    return fired
