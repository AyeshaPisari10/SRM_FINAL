"""
Orchestrate the full analytics pipeline:
  load → clean → enrich → aggregates → performance score
  → financial risk (yfinance + Finnhub LIVE)
  → geopolitical risk (Open-Meteo + USGS + GDACS + News LIVE)
  → dependency risk (from PO data)
  → overall risk
  → artifacts (CSVs + JSON manifest).

ALL risk data is fetched LIVE. Only PO/supplier/material data is static.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from analytics.aggregates import build_aggregate_tables
from analytics.cleaning import build_data_quality_report, clean_sources
from analytics.data_loader import load_config, load_sources, output_dir
from analytics.dependency_risk import calculate_dependency_risk
from analytics.financial_risk import calculate_financial_risk
from analytics.geopolitical_risk import calculate_geopolitical_risk
from analytics.joins import build_enriched_po
from analytics.line_metrics import add_line_metrics
from analytics.overall_risk import calculate_overall_risk
from analytics.rules import evaluate_rules
from analytics.scoring import apply_performance_score

logger = logging.getLogger(__name__)


def _format_dates_for_csv(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.strftime("%Y-%m-%d")
    return out


def run_pipeline(srm_root: Path, config_path: Path) -> Path:
    cfg = load_config(config_path)
    sources = load_sources(cfg, srm_root)

    # ── Step 1: Clean and normalise (remove incomplete suppliers) ──────
    sources = clean_sources(sources)
    logger.info("Data cleaning complete — %d suppliers", len(sources["supplier_master"]))

    # ── Step 2: Enrich PO lines ───────────────────────────────────────
    enriched = build_enriched_po(sources, cfg["joins"]["enriched_po"])
    enriched = add_line_metrics(enriched)

    dest = output_dir(cfg, srm_root)
    enriched_out = _format_dates_for_csv(enriched)
    enriched_path = dest / "enriched_po_lines.csv"
    enriched_out.to_csv(enriched_path, index=False)
    logger.info("Wrote %s", enriched_path)

    # ── Step 3: Aggregate KPIs + performance score ────────────────────
    aggregates = build_aggregate_tables(enriched, cfg["aggregate_profiles"])
    profile_group_by = {p["id"]: p["group_by"] for p in cfg["aggregate_profiles"]}
    scored = apply_performance_score(aggregates, cfg["performance_score"])

    for pid, tbl in scored.items():
        path = dest / f"{pid}.csv"
        tbl.to_csv(path, index=False)
        logger.info("Wrote %s", path)

    # ── Step 4: Financial risk (LIVE: yfinance + Finnhub) ─────────────
    config_dir = config_path.parent
    supplier_kpis = scored["supplier_kpis"]
    finnhub_key = os.environ.get("FINNHUB_API_KEY", "")

    financial_risk = calculate_financial_risk(
        supplier_kpis, config_dir,
        po_data=sources.get("po_data"),
        material_master=sources.get("material_master"),
        finnhub_api_key=finnhub_key,
    )
    financial_risk.to_csv(dest / "financial_risk.csv", index=False)
    logger.info("Wrote financial_risk.csv")

    # ── Step 5: Geopolitical risk (LIVE: Open-Meteo + USGS + GDACS + News)
    geopolitical_risk = calculate_geopolitical_risk(supplier_kpis, config_dir)
    geopolitical_risk.to_csv(dest / "geopolitical_risk.csv", index=False)
    logger.info("Wrote geopolitical_risk.csv")

    # ── Step 6: Dependency risk (from PO data + config thresholds) ────
    dep_cfg = cfg.get("dependency_risk", {})
    dependency_risk = calculate_dependency_risk(
        enriched, supplier_kpis, sources["supplier_master"], dep_cfg,
    )
    dependency_risk.to_csv(dest / "dependency_risk.csv", index=False)
    logger.info("Wrote dependency_risk.csv")

    # ── Step 7: Overall risk (composite of all 4) ─────────────────────
    overall_cfg = cfg.get("overall_risk", {
        "weights": {"performance": 0.30, "financial": 0.25, "geopolitical": 0.20, "dependency": 0.25},
        "risk_levels": {"LOW": {"min": 0, "max": 22}, "MEDIUM": {"min": 22, "max": 31.25},
                        "HIGH": {"min": 31.25, "max": 34}, "CRITICAL": {"min": 34, "max": 100.001}},
    })
    overall = calculate_overall_risk(
        supplier_kpis, financial_risk, geopolitical_risk, dependency_risk, overall_cfg,
    )
    overall.to_csv(dest / "supplier_risk_scores.csv", index=False)
    logger.info("Wrote supplier_risk_scores.csv")

    # ── Step 8: Rules ─────────────────────────────────────────────────
    fired = evaluate_rules(scored, cfg["rules"], profile_group_by)
    rules_path = dest / "rules_firing.json"
    with open(rules_path, "w", encoding="utf-8") as f:
        json.dump(
            {"generated_at_utc": datetime.now(timezone.utc).isoformat(),
             "count": len(fired), "events": fired},
            f, indent=2,
        )
    logger.info("Wrote %s (%s events)", rules_path, len(fired))

    # ── Step 9: Data quality report ───────────────────────────────────
    dq_report = build_data_quality_report(sources["supplier_master"])
    with open(dest / "data_quality_report.json", "w", encoding="utf-8") as f:
        json.dump(dq_report, f, indent=2)
    logger.info("Wrote data_quality_report.json")

    # ── Step 10: Manifest ─────────────────────────────────────────────
    manifest: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "schema_version": cfg.get("schema_version"),
        "data_sources": {
            "static": ["po_data.csv", "supplier_master.csv", "material_master.csv", "supplier_material.csv"],
            "live": {
                "financial": "yfinance (fundamentals) + Finnhub (news sentiment)",
                "geopolitical": "Open-Meteo (weather) + USGS (earthquakes) + GDACS (disasters) + Google News RSS",
            },
        },
        "config_path": str(config_path),
        "srm_root": str(srm_root),
        "risk_dimensions": ["performance", "financial", "geopolitical", "dependency", "overall"],
        "supplier_count": len(supplier_kpis),
        "rows": {
            "enriched_po_lines": len(enriched),
            **{k: len(v) for k, v in scored.items()},
            "financial_risk": len(financial_risk),
            "geopolitical_risk": len(geopolitical_risk),
            "dependency_risk": len(dependency_risk),
            "overall_risk": len(overall),
        },
        "risk_distribution": {
            "performance": overall["performance_risk_level"].value_counts().to_dict(),
            "financial": overall["financial_risk_level"].value_counts().to_dict(),
            "geopolitical": overall["geopolitical_risk_level"].value_counts().to_dict(),
            "dependency": overall["dependency_risk_level"].value_counts().to_dict(),
            "overall": overall["overall_risk_level"].value_counts().to_dict(),
        },
        "outputs": {
            "directory": str(dest),
            "files": sorted(p.name for p in dest.iterdir() if p.is_file()),
        },
    }
    with open(dest / "analytics_run_manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    _print_summary(manifest)
    return dest


def _print_summary(manifest: dict[str, Any]) -> None:
    print("\n" + "=" * 60)
    print("  SUPPLY RISK MANAGEMENT — ANALYTICS RUN COMPLETE")
    print("  All risk data fetched LIVE (not static)")
    print("=" * 60)
    dist = manifest.get("risk_distribution", {})
    for dim in ["performance", "financial", "geopolitical", "dependency", "overall"]:
        counts = dist.get(dim, {})
        parts = ", ".join(f"{k}: {v}" for k, v in counts.items())
        print(f"  {dim.upper():15s} → {parts}")
    print(f"\n  Suppliers:  {manifest.get('supplier_count', '?')}")
    print(f"  Output:     {manifest['outputs']['directory']}")
    print(f"  Files:      {len(manifest['outputs']['files'])}")
    ds = manifest.get("data_sources", {}).get("live", {})
    print(f"  Financial:  {ds.get('financial', '?')}")
    print(f"  Geopolitical: {ds.get('geopolitical', '?')}")
    print("=" * 60 + "\n")
