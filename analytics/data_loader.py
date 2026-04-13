"""
Load analytics input CSVs; folder name comes from config (e.g. Processed_data).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)


def load_config(config_path: Path) -> dict[str, Any]:
    with open(config_path, encoding="utf-8") as f:
        return json.load(f)


def load_sources(cfg: dict[str, Any], srm_root: Path) -> dict[str, pd.DataFrame]:
    rel = Path(cfg["paths"]["final_data_dir"])
    base = (srm_root / rel).resolve()
    files = cfg["source_files"]
    out: dict[str, pd.DataFrame] = {}
    for key, name in files.items():
        path = base / name
        if not path.exists():
            raise FileNotFoundError(f"Missing data file: {path}")
        out[key] = pd.read_csv(path)
        logger.info("Loaded %s rows from %s", len(out[key]), path.name)
    return out


def output_dir(cfg: dict[str, Any], srm_root: Path) -> Path:
    rel = Path(cfg["paths"]["output_dir"])
    d = (srm_root / rel).resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d
