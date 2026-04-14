"""
On-demand risk engine — called by frontend/agent when user picks a filter.

Usage:
    from analytics.risk_api import RiskEngine
    engine = RiskEngine()

    # User picks supplier V003 + financial risk
    result = engine.get_financial_risk("V003")

    # User picks supplier V003 + geopolitical risk
    result = engine.get_geopolitical_risk(supplier_id="V003")

    # User picks country INDONESIA + geopolitical risk
    result = engine.get_geopolitical_risk(country="INDONESIA")

    # All risks for a supplier
    result = engine.get_all_risks("V003")

Nothing is pre-generated. Financial + geopolitical data is fetched LIVE on every call.
Performance + dependency are calculated from PO data (which is the only static source).
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import numpy as np
import pandas as pd

from analytics import ssl_compat
from analytics.geopolitical_risk import (
    GEO_RISK_LEVELS as _GEO_RISK_LEVELS,
    GEO_WEIGHTS as _GEO_COMPONENT_WEIGHTS,
    NEGATIVE_KEYWORDS as GEO_NEGATIVE_KEYWORDS,
    WAR_CONFLICT_KEYWORDS,
    _climate_baseline_risk,
    _gdacs_text_matches_country,
)

logger = logging.getLogger(__name__)

try:
    import yfinance as yf
except ImportError:
    yf = None

try:
    import requests
except ImportError:
    requests = None

try:
    import feedparser
except ImportError:
    feedparser = None

FINNHUB_API_KEY = "d7b5r81r01ql9e4led00d7b5r81r01ql9e4led0g"

_SRM_ROOT = Path(__file__).resolve().parent.parent

_OVERALL_RISK_LEVELS_CACHE: dict[str, dict[str, float]] | None = None
_PERFORMANCE_RISK_LEVELS_CACHE: dict[str, dict[str, float]] | None = None
_DEPENDENCY_RISK_LEVELS_CACHE: dict[str, dict[str, float]] | None = None


def _get_dependency_risk_levels() -> dict[str, dict[str, float]]:
    """Aligned with analytics/config/po_analytics_rules.json → dependency_risk.risk_levels."""
    global _DEPENDENCY_RISK_LEVELS_CACHE
    if _DEPENDENCY_RISK_LEVELS_CACHE is not None:
        return _DEPENDENCY_RISK_LEVELS_CACHE
    path = _SRM_ROOT / "analytics" / "config" / "po_analytics_rules.json"
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)
        lv = rules.get("dependency_risk", {}).get("risk_levels")
        if isinstance(lv, dict) and lv:
            _DEPENDENCY_RISK_LEVELS_CACHE = lv
            return _DEPENDENCY_RISK_LEVELS_CACHE
    except Exception:
        pass
    _DEPENDENCY_RISK_LEVELS_CACHE = {
        "LOW": {"min": 0, "max": 16},
        "MEDIUM": {"min": 16, "max": 26},
        "HIGH": {"min": 26, "max": 34},
        "CRITICAL": {"min": 34, "max": 100.001},
    }
    return _DEPENDENCY_RISK_LEVELS_CACHE


def _get_performance_risk_levels() -> dict[str, dict[str, float]]:
    """Aligned with analytics/config/po_analytics_rules.json → performance_score.risk_levels."""
    global _PERFORMANCE_RISK_LEVELS_CACHE
    if _PERFORMANCE_RISK_LEVELS_CACHE is not None:
        return _PERFORMANCE_RISK_LEVELS_CACHE
    path = _SRM_ROOT / "analytics" / "config" / "po_analytics_rules.json"
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)
        lv = rules.get("performance_score", {}).get("risk_levels")
        if isinstance(lv, dict) and lv:
            _PERFORMANCE_RISK_LEVELS_CACHE = lv
            return _PERFORMANCE_RISK_LEVELS_CACHE
    except Exception:
        pass
    _PERFORMANCE_RISK_LEVELS_CACHE = {
        "LOW": {"min": 0, "max": 18},
        "MEDIUM": {"min": 18, "max": 26},
        "HIGH": {"min": 26, "max": 32},
        "CRITICAL": {"min": 32, "max": 100.001},
    }
    return _PERFORMANCE_RISK_LEVELS_CACHE


def _get_overall_risk_levels() -> dict[str, dict[str, float]]:
    """Aligned with analytics/config/po_analytics_rules.json → overall_risk.risk_levels."""
    global _OVERALL_RISK_LEVELS_CACHE
    if _OVERALL_RISK_LEVELS_CACHE is not None:
        return _OVERALL_RISK_LEVELS_CACHE
    path = _SRM_ROOT / "analytics" / "config" / "po_analytics_rules.json"
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)
        lv = rules.get("overall_risk", {}).get("risk_levels")
        if isinstance(lv, dict) and lv:
            _OVERALL_RISK_LEVELS_CACHE = lv
            return _OVERALL_RISK_LEVELS_CACHE
    except Exception:
        pass
    _OVERALL_RISK_LEVELS_CACHE = {
        "LOW": {"min": 0, "max": 22},
        "MEDIUM": {"min": 22, "max": 31.25},
        "HIGH": {"min": 31.25, "max": 34},
        "CRITICAL": {"min": 34, "max": 100.001},
    }
    return _OVERALL_RISK_LEVELS_CACHE


def _overall_risk_level_from_score(score: float) -> str:
    levels = _get_overall_risk_levels()
    for name in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        b = levels.get(name)
        if not b:
            continue
        if float(b["min"]) <= score < float(b["max"]):
            return name
    return "CRITICAL"


COUNTRY_COORDS = {
    "CHINA": (35.86, 104.20), "VIETNAM": (14.06, 108.28),
    "INDONESIA": (-0.79, 113.92), "TAIWAN": (23.70, 120.96),
    "KOREA": (35.91, 127.77), "THAILAND": (15.87, 100.99),
    "INDIA": (20.59, 78.96), "BRAZIL": (-14.24, -51.93),
    "JAPAN": (36.20, 138.25), "USA": (37.09, -95.71),
    "UK": (55.38, -3.44), "SWEDEN": (60.13, 18.64),
}

COUNTRY_BOUNDS = {
    "CHINA": {"minlat": 18, "maxlat": 54, "minlon": 73, "maxlon": 135},
    "VIETNAM": {"minlat": 8, "maxlat": 24, "minlon": 102, "maxlon": 110},
    "INDONESIA": {"minlat": -11, "maxlat": 6, "minlon": 95, "maxlon": 141},
    "TAIWAN": {"minlat": 21, "maxlat": 26, "minlon": 119, "maxlon": 123},
    "KOREA": {"minlat": 33, "maxlat": 39, "minlon": 124, "maxlon": 132},
    "THAILAND": {"minlat": 5, "maxlat": 21, "minlon": 97, "maxlon": 106},
    "INDIA": {"minlat": 6, "maxlat": 36, "minlon": 68, "maxlon": 98},
    "BRAZIL": {"minlat": -34, "maxlat": 6, "minlon": -74, "maxlon": -34},
    "JAPAN": {"minlat": 24, "maxlat": 46, "minlon": 122, "maxlon": 154},
    "USA": {"minlat": 24, "maxlat": 50, "minlon": -125, "maxlon": -66},
    "UK": {"minlat": 49, "maxlat": 61, "minlon": -8, "maxlon": 2},
    "SWEDEN": {"minlat": 55, "maxlat": 70, "minlon": 10, "maxlon": 25},
}

# Finnhub headlines: keyword scan (not transformer sentiment).
NEGATIVE_COMPANY_KEYWORDS = frozenset({
    "lawsuit", "investigation", "recall", "downgrade", "loss", "debt",
    "default", "bankruptcy", "layoff", "decline", "miss", "warning",
    "fraud", "scandal", "fine", "penalty", "restructuring", "shutdown",
    "insolvency", "litigation", "probe", "sec investigation", "write-down",
    "going concern", "breach", "covenant",
})


def _risk_level(score: float, levels: dict) -> str:
    for name, bounds in levels.items():
        if bounds["min"] <= score < bounds["max"]:
            return name
    return "CRITICAL"


def _live_overall_pillar_weights() -> dict[str, float]:
    """Aligned with analytics/config/po_analytics_rules.json → overall_risk.weights."""
    path = _SRM_ROOT / "analytics" / "config" / "po_analytics_rules.json"
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)
        w = rules.get("overall_risk", {}).get("weights") or {}
        out = {k: float(w[k]) for k in ("performance", "financial", "geopolitical", "dependency") if k in w}
        if len(out) == 4:
            return out
    except Exception:
        pass
    return {"performance": 0.30, "financial": 0.25, "geopolitical": 0.20, "dependency": 0.25}


class RiskEngine:
    """
    On-demand risk calculator. Loads PO data once, fetches everything else live.
    """

    def __init__(self, srm_root: Path | str | None = None):
        root = Path(srm_root) if srm_root else _SRM_ROOT
        data_dir = root / "Processed_data"

        logger.info("Loading data from %s", data_dir)
        self.po_data = pd.read_csv(data_dir / "po_data.csv")
        self.supplier_master = pd.read_csv(data_dir / "supplier_master.csv")
        self.material_master = pd.read_csv(data_dir / "material_master.csv")
        self.supplier_material = pd.read_csv(data_dir / "supplier_material.csv")
        logger.info("Loaded: PO=%d rows, Suppliers=%d, Materials=%d, Links=%d",
                     len(self.po_data), len(self.supplier_master),
                     len(self.material_master), len(self.supplier_material))

        config_path = root / "analytics" / "config" / "financial_proxy_map.json"
        with open(config_path) as f:
            self.proxy_cfg = json.load(f)
        logger.info("Financial proxy config loaded — %d direct overrides, %d domain proxies",
                     len([k for k in self.proxy_cfg.get("direct_overrides", {}) if not k.startswith("_")]),
                     len([k for k in self.proxy_cfg.get("domain_region_proxy", {}) if not k.startswith("_")]))

        self._clean_data()
        self._build_kpis()
        logger.info("RiskEngine ready — %d clean suppliers, %d PO lines, %d countries",
                     len(self.supplier_master), len(self._enriched_po),
                     self.supplier_master["country"].nunique())

    # ── Data prep (run once on init) ──────────────────────────────────

    def _clean_data(self):
        sm = self.supplier_master
        before_count = len(sm)
        normalize = {"Indonesia": "INDONESIA", "Vietnam": "VIETNAM", "CN": "CHINA",
                      "VN": "VIETNAM", "DONGGUAN": "CHINA", "SUEDE": "SWEDEN", "TR1": "JAPAN"}
        sm["country"] = sm["country"].astype(str).str.strip().replace(normalize)

        bad_mco = sm["vendor_mco"].astype(str).str.strip().str.upper().isin({"UNK", "0", "", "NAN"})
        mco_fixed = int(bad_mco.sum())
        c2m = {"INDONESIA": "ID", "CHINA": "CN", "VIETNAM": "VN", "TAIWAN": "TW",
               "KOREA": "KR", "THAILAND": "TH", "INDIA": "IN", "BRAZIL": "BR",
               "JAPAN": "JP", "USA": "US", "UK": "UK", "SWEDEN": "SE"}
        for idx in sm[bad_mco].index:
            c = sm.at[idx, "country"]
            if c in c2m:
                sm.at[idx, "vendor_mco"] = c2m[c]

        is_unknown = (sm["country"].str.upper() == "UNKNOWN") | \
                     sm["vendor_mco"].astype(str).str.strip().str.upper().isin({"UNK", "0", "", "NAN"})
        removed_ids = set(sm[is_unknown]["supplier_id"].astype(str))
        sm = sm[~is_unknown].reset_index(drop=True)
        self.supplier_master = sm

        po_before = len(self.po_data)
        self.po_data = self.po_data[~self.po_data["supplier_id"].astype(str).isin(removed_ids)].reset_index(drop=True)
        self.supplier_material = self.supplier_material[
            ~self.supplier_material["supplier_id"].astype(str).isin(removed_ids)
        ].reset_index(drop=True)

        logger.info("CLEAN: %d suppliers → %d (removed %d). MCO derived for %d. PO lines: %d → %d",
                     before_count, len(sm), len(removed_ids), mco_fixed,
                     po_before, len(self.po_data))
        logger.debug("CLEAN: removed supplier IDs: %s", sorted(removed_ids))

    def _build_kpis(self):
        po = self.po_data.copy()
        po["po_due_date"] = pd.to_datetime(po["po_due_date"], errors="coerce")
        po["arrival_date"] = pd.to_datetime(po["arrival_date"], errors="coerce")
        po["shipment_date"] = pd.to_datetime(po["shipment_date"], errors="coerce")
        po["delivery_delay_days"] = (po["arrival_date"] - po["po_due_date"]).dt.days
        pq = pd.to_numeric(po["po_quantity"], errors="coerce")
        sq = pd.to_numeric(po["shipped_quantity"], errors="coerce")
        rj = pd.to_numeric(po["rm_rejected"], errors="coerce")
        po["fill_rate_pct"] = (sq / pq.replace(0, pd.NA)) * 100.0
        po["rejection_rate_pct"] = (rj / sq.replace(0, pd.NA)) * 100.0
        po["material_code"] = po.get("material", po.get("material_code", "")).astype(str)
        self._enriched_po = po
        logger.info("KPI BUILD: %d PO lines enriched. Delay mean=%.2f, Quality mean=%.2f, Fill mean=%.2f%%, Rej mean=%.2f%%",
                     len(po), po["delivery_delay_days"].mean(),
                     pd.to_numeric(po["quality_score"], errors="coerce").mean(),
                     po["fill_rate_pct"].mean(), po["rejection_rate_pct"].mean())

    def _get_supplier_info(self, supplier_id: str) -> dict | None:
        sid = str(supplier_id).strip()
        sm = self.supplier_master
        row = sm[sm["supplier_id"].astype(str) == sid]
        if row.empty:
            return None
        r = row.iloc[0]
        return {
            "supplier_id": sid,
            "supplier_name": str(r.get("supplier_name", "")),
            "country": str(r.get("country", "UNKNOWN")),
            "vendor_mco": str(r.get("vendor_mco", "")),
        }

    def get_available_suppliers(self) -> list[dict]:
        """List all available suppliers for frontend dropdown."""
        result = []
        for _, r in self.supplier_master.iterrows():
            result.append({
                "supplier_id": str(r["supplier_id"]),
                "supplier_name": str(r.get("supplier_name", "")),
                "country": str(r.get("country", "")),
            })
        return result

    def get_available_countries(self) -> list[str]:
        """List all available countries for frontend dropdown."""
        return sorted(self.supplier_master["country"].dropna().unique().tolist())

    def get_available_materials(self) -> list[dict]:
        """List all available materials for frontend dropdown."""
        mm = self.material_master
        return [
            {
                "material_code": str(r["material_code"]),
                "material_class": str(r["material_class"]),
                "material_subclass": str(r["material_subclass"]),
                "material_key": str(r.get("material_key", "") or ""),
            }
            for _, r in mm.iterrows()
        ]

    def get_alternate_suppliers(
        self,
        supplier_id: str,
        material_code: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """
        Suppliers that share at least one material with the focal supplier (from supplier_material links).
        """
        sid = str(supplier_id).strip()
        sm_link = self.supplier_material
        mats = sm_link[sm_link["supplier_id"].astype(str) == sid]["material_code"].astype(str).unique().tolist()
        if material_code:
            mc = str(material_code).strip()
            mats = [mc] if mc in mats else []
        if not mats:
            return {
                "focal_supplier_id": sid,
                "materials_considered": [],
                "alternates": [],
                "note": "No linked materials for this supplier (or material filter did not match).",
            }

        alt_df = sm_link[sm_link["material_code"].astype(str).isin(mats)]
        alt_df = alt_df[alt_df["supplier_id"].astype(str) != sid]
        share: dict[str, set[str]] = defaultdict(set)
        meta: dict[str, dict[str, str]] = {}
        for _, r in alt_df.iterrows():
            other = str(r["supplier_id"])
            share[other].add(str(r["material_code"]))
            if other not in meta:
                meta[other] = {
                    "supplier_name": str(r.get("supplier_name", "")),
                    "country": str(r.get("country", "")),
                }

        alts: list[dict[str, Any]] = []
        for other, mset in sorted(share.items(), key=lambda x: -len(x[1]))[:limit]:
            m = meta.get(other, {})
            alts.append(
                {
                    "supplier_id": other,
                    "supplier_name": m.get("supplier_name", ""),
                    "country": m.get("country", ""),
                    "shared_material_count": len(mset),
                    "shared_material_codes": sorted(mset)[:30],
                }
            )
        return {
            "focal_supplier_id": sid,
            "materials_considered": mats,
            "alternates": alts,
        }

    # ══════════════════════════════════════════════════════════════════
    #  FINANCIAL RISK — fetched LIVE from yfinance + Finnhub
    # ══════════════════════════════════════════════════════════════════

    def get_financial_risk(self, supplier_id: str) -> dict:
        """Fetch live financial data for one supplier, calculate score, return."""
        info = self._get_supplier_info(supplier_id)
        if not info:
            return {"error": f"Supplier {supplier_id} not found"}

        domain = self._resolve_domain(supplier_id)
        ticker, reason = self._resolve_ticker(supplier_id, domain, info["country"])
        logger.info("FINANCIAL [%s] domain=%s, ticker=%s, reason=%s", supplier_id, domain, ticker, reason)

        yf_data = self._fetch_yfinance(ticker) if ticker else None
        fh_data = self._fetch_finnhub_news(ticker) if ticker else None

        if yf_data:
            logger.info("FINANCIAL [%s] yfinance → D/E=%.3f, CR=%.3f, PM=%.2f%%, vol=%.4f, return=%.3f",
                         supplier_id,
                         yf_data.get("debt_to_equity") or 0, yf_data.get("current_ratio") or 0,
                         yf_data.get("profit_margin_pct") or 0, yf_data.get("daily_volatility") or 0,
                         yf_data.get("annual_return") or 0)
        else:
            logger.warning("FINANCIAL [%s] yfinance returned NO DATA for %s", supplier_id, ticker)

        if fh_data:
            logger.info("FINANCIAL [%s] finnhub → %d articles, %d negative, sentiment_risk=%.1f",
                         supplier_id, fh_data.get("total_articles", 0),
                         fh_data.get("negative_articles", 0), fh_data.get("news_sentiment_risk") or 0)
        else:
            logger.debug("FINANCIAL [%s] finnhub returned no data for %s", supplier_id, ticker)

        weights = self.proxy_cfg["financial_risk_weights"]
        levels = self.proxy_cfg["risk_levels"]
        components, composite = self._score_financial(yf_data, fh_data, weights)
        logger.info("FINANCIAL [%s] components=%s → score=%.2f, level=%s",
                     supplier_id, {k: round(v, 2) for k, v in components.items() if v is not None},
                     composite or 0, _risk_level(composite, levels) if composite else "N/A")

        return {
            **info,
            "domain": domain,
            "proxy_ticker": ticker or "NONE",
            "mapping_reason": reason,
            "components": {k: v for k, v in components.items() if v is not None},
            "financial_risk_score": composite,
            "financial_risk_level": _risk_level(composite, levels) if composite is not None else "DATA_UNAVAILABLE",
            "yfinance_data": {k: v for k, v in (yf_data or {}).items() if k != "ticker"},
            "finnhub_data": {
                "total_articles": fh_data.get("total_articles", 0) if fh_data else 0,
                "negative_articles": fh_data.get("negative_articles", 0) if fh_data else 0,
                "sample_headlines": fh_data.get("sample_headlines", []) if fh_data else [],
            },
            "data_sources": ["yfinance"] + (["finnhub"] if fh_data else []),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }

    def _resolve_domain(self, supplier_id: str) -> str:
        sid = str(supplier_id)
        po = self._enriched_po
        sup_pos = po[po["supplier_id"].astype(str) == sid]
        if sup_pos.empty:
            return "_unknown"
        mat_col = "material_code"
        materials = sup_pos[mat_col].unique()
        mm = self.material_master.copy()
        mm["material_code"] = mm["material_code"].astype(str)
        matched = mm[mm["material_code"].isin(materials)]
        return matched["material_class"].mode().iloc[0] if len(matched) > 0 else "_unknown"

    def _resolve_ticker(self, supplier_id: str, domain: str, country: str) -> tuple[str | None, str]:
        overrides = self.proxy_cfg.get("direct_overrides", {})
        if supplier_id in overrides:
            e = overrides[supplier_id]
            return e["ticker"], f"direct_parent: {e['reason']}"
        dm = self.proxy_cfg.get("domain_region_proxy", {}).get(domain, {})
        if country in dm:
            e = dm[country]
            return e["ticker"], f"proxy: {domain}/{country} → {e['company']}"
        if "_default" in dm:
            e = dm["_default"]
            return e["ticker"], f"proxy: {domain}/_default → {e['company']}"
        return None, f"no_proxy: {domain}/{country}"

    def _fetch_yfinance(self, ticker: str) -> dict | None:
        if not yf:
            logger.warning("YFINANCE: library not installed, skipping %s", ticker)
            return None
        try:
            logger.debug("YFINANCE: fetching ticker=%s (1y history + fundamentals)", ticker)
            sess = ssl_compat.get_yfinance_session()
            t = yf.Ticker(ticker, session=sess) if sess is not None else yf.Ticker(ticker)
            info = t.info or {}
            hist = t.history(period="1y")
            if hist.empty:
                logger.warning("YFINANCE: empty history for %s", ticker)
                return None
            daily_ret = hist["Close"].pct_change(fill_method=None).dropna()
            raw_de = info.get("debtToEquity")
            raw_cr = info.get("currentRatio")
            raw_pm = info.get("profitMargins")
            result = {
                "ticker": ticker,
                "debt_to_equity": float(raw_de) / 100.0 if raw_de is not None else None,
                "current_ratio": float(raw_cr) if raw_cr is not None else None,
                "profit_margin_pct": float(raw_pm) * 100.0 if raw_pm is not None else None,
                "daily_volatility": float(daily_ret.std()) if len(daily_ret) > 5 else None,
                "annual_return": float((hist["Close"].iloc[-1] / hist["Close"].iloc[0]) - 1) if len(hist) > 1 else None,
                "company_name": info.get("shortName", ""),
                "sector": info.get("sector", ""),
                "market_cap": info.get("marketCap"),
            }
            logger.debug("YFINANCE: %s → D/E=%s, CR=%s, PM=%s, vol=%s, ret=%s",
                          ticker, raw_de, raw_cr, raw_pm,
                          result["daily_volatility"], result["annual_return"])
            return result
        except Exception as e:
            logger.warning("yfinance failed for %s: %s", ticker, e)
            return None

    def _fetch_finnhub_news(self, ticker: str) -> dict | None:
        if not requests:
            logger.warning("FINNHUB: requests library not installed, skipping %s", ticker)
            return None
        fh_sym = ticker.split(".")[0]
        try:
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=30)
            url = (f"https://finnhub.io/api/v1/company-news?symbol={fh_sym}"
                   f"&from={start.strftime('%Y-%m-%d')}&to={end.strftime('%Y-%m-%d')}"
                   f"&token={FINNHUB_API_KEY}")
            logger.debug("FINNHUB: GET %s", url.replace(FINNHUB_API_KEY, "***"))
            r = ssl_compat.http_get(url)
            r.raise_for_status()
            articles = r.json()
            if not isinstance(articles, list):
                logger.warning("FINNHUB: unexpected response type for %s: %s", ticker, type(articles).__name__)
                return None
            neg = sum(
                1 for a in articles
                if any(kw in (a.get("headline", "") + " " + a.get("summary", "")).lower() for kw in NEGATIVE_COMPANY_KEYWORDS)
            )
            logger.debug("FINNHUB: %s → %d articles, %d negative", ticker, len(articles), neg)
            vol_signal = min(14.0, math.sqrt(float(len(articles))) * 1.8) if articles else 0.0
            return {
                "total_articles": len(articles),
                "negative_articles": neg,
                "news_sentiment_risk": min(100.0, neg * 22 + vol_signal) if articles else None,
                "sample_headlines": [a.get("headline", "")[:120] for a in articles[:5]],
            }
        except Exception as e:
            logger.debug("Finnhub failed for %s: %s", ticker, e)
            return None

    def _score_financial(self, yf_data, fh_data, weights) -> tuple[dict, float | None]:
        if yf_data is None and fh_data is None:
            return {}, None
        de = yf_data.get("debt_to_equity") if yf_data else None
        cr = yf_data.get("current_ratio") if yf_data else None
        pm = yf_data.get("profit_margin_pct") if yf_data else None
        vol = yf_data.get("daily_volatility") if yf_data else None
        ret = yf_data.get("annual_return") if yf_data else None
        news = fh_data.get("news_sentiment_risk") if fh_data else None
        scored = {
            "debt_risk": min(100, max(0, de * 30)) if de is not None else None,
            "liquidity_risk": max(0, min(100, (2.0 - cr) * 60)) if cr is not None else None,
            "profitability_risk": max(0, min(100, (10.0 - pm) * 12)) if pm is not None else None,
            "volatility_risk": min(100, max(0, vol * 4000)) if vol is not None else None,
            "market_trend_risk": max(0, min(100, -ret * 200)) if ret is not None else None,
            "news_sentiment_risk": news,
        }
        avail = {k: v for k, v in scored.items() if v is not None and k in weights}
        if not avail:
            return scored, None
        tw = sum(weights[k] for k in avail)
        comp = sum(avail[k] * (weights[k] / tw) for k in avail)
        return scored, round(max(0, min(100, comp)), 2)

    # ══════════════════════════════════════════════════════════════════
    #  GEOPOLITICAL RISK — fetched LIVE from 4 APIs
    # ══════════════════════════════════════════════════════════════════

    def get_geopolitical_risk(self, supplier_id: str | None = None, country: str | None = None) -> dict:
        """Fetch live geopolitical data for a supplier or country."""
        if supplier_id and not country:
            info = self._get_supplier_info(supplier_id)
            if not info:
                return {"error": f"Supplier {supplier_id} not found"}
            country = info["country"]
        elif not country:
            return {"error": "Provide supplier_id or country"}
        else:
            info = {"supplier_id": None, "supplier_name": None, "country": country}

        logger.info("GEO [%s] fetching live data for country=%s", supplier_id or "direct", country)

        ssl_compat.ensure_insecure_ssl_environment()

        weather = self._fetch_weather(country)
        logger.info("GEO [%s] Open-Meteo weather → score=%.2f", country, weather["score"])

        earthquakes = self._fetch_earthquakes(country)
        logger.info("GEO [%s] USGS earthquakes → score=%.2f, quakes=%d", country, earthquakes["score"], len(earthquakes["detail"]))

        disasters = self._fetch_disasters(country)
        logger.info("GEO [%s] GDACS disasters → score=%.2f, alerts=%d", country, disasters["score"], len(disasters["detail"]))

        news = self._fetch_geo_news(country)
        logger.info("GEO [%s] Google News → score=%.2f, articles=%d", country, news["score"], len(news["detail"]))

        components = {
            "weather_severity_risk": weather["score"],
            "earthquake_risk": earthquakes["score"],
            "disaster_alert_risk": disasters["score"],
            "news_sentiment_risk": news["score"],
        }
        w = dict(_GEO_COMPONENT_WEIGHTS)
        levels = dict(_GEO_RISK_LEVELS)

        composite = round(sum(components[k] * w[k] for k in w), 2)
        logger.info("GEO [%s] components=%s → score=%.2f, level=%s",
                     country, {k: round(v, 2) for k, v in components.items()},
                     composite, _risk_level(composite, levels))

        return {
            **info,
            "components": components,
            "geopolitical_risk_score": composite,
            "geopolitical_risk_level": _risk_level(composite, levels),
            "live_data": {
                "weather_forecast": weather["detail"],
                "recent_earthquakes": earthquakes["detail"],
                "active_disasters": disasters["detail"],
                "supply_chain_news": news["detail"],
                "war_conflict_news": news["detail"],
            },
            "data_sources": ["open-meteo", "usgs", "gdacs", "google-news-rss-war-scan"],
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }

    def _fetch_weather(self, country: str) -> dict:
        if not requests:
            return {"score": 0, "detail": {"error": "requests not installed"}}
        coords = COUNTRY_COORDS.get(country)
        if not coords:
            logger.warning("WEATHER: no coords for country=%s", country)
            return {"score": 0, "detail": {"error": f"no coords for {country}"}}
        try:
            url = (f"https://api.open-meteo.com/v1/forecast?latitude={coords[0]}&longitude={coords[1]}"
                   f"&daily=weather_code,precipitation_sum,wind_speed_10m_max&timezone=auto&forecast_days=7")
            logger.debug("WEATHER: GET %s", url)
            r = ssl_compat.http_get(url)
            r.raise_for_status()
            data = r.json()
            daily = data.get("daily", {})
            codes = daily.get("weather_code", [])
            precip = daily.get("precipitation_sum", [])
            wind = daily.get("wind_speed_10m_max", [])
            sev = 0.0
            for i, c in enumerate(codes):
                if c is None: continue
                c = int(c)
                if c >= 95: sev += 25
                elif c >= 80: sev += 12
                elif c >= 71: sev += 15
                elif c >= 61: sev += 10
                elif c >= 51: sev += 5
                p = precip[i] if i < len(precip) and precip[i] else 0
                if p > 50: sev += 15
                elif p > 20: sev += 8
                w = wind[i] if i < len(wind) and wind[i] else 0
                if w > 80: sev += 15
                elif w > 50: sev += 8
            live = min(100, (sev / (7 * 55)) * 100)
            base = _climate_baseline_risk(coords[0])
            score = min(100.0, live * 0.68 + base * 0.32)
            logger.debug("WEATHER [%s] raw_severity=%.1f/385, codes=%s, precip=%s, wind=%s → score=%.2f",
                          country, sev, codes, precip, wind, score)
            return {"score": round(score, 2), "detail": {
                "weather_codes": codes, "precipitation_mm": precip, "max_wind_kmh": wind,
            }}
        except Exception as e:
            logger.warning("WEATHER [%s] fetch failed: %s", country, e)
            return {"score": 0, "detail": {"error": str(e)}}

    def _fetch_earthquakes(self, country: str) -> dict:
        if not requests:
            return {"score": 0, "detail": []}
        bounds = COUNTRY_BOUNDS.get(country)
        if not bounds:
            logger.debug("EARTHQUAKE: no bounds for country=%s, skipping", country)
            return {"score": 0, "detail": []}
        try:
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=30)
            url = (f"https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&minmagnitude=4.0"
                   f"&starttime={start.strftime('%Y-%m-%d')}&endtime={end.strftime('%Y-%m-%d')}"
                   f"&minlatitude={bounds['minlat']}&maxlatitude={bounds['maxlat']}"
                   f"&minlongitude={bounds['minlon']}&maxlongitude={bounds['maxlon']}"
                   f"&orderby=magnitude&limit=30")
            logger.debug("EARTHQUAKE: GET %s", url[:120])
            r = ssl_compat.http_get(url)
            r.raise_for_status()
            features = r.json().get("features", [])
            sev = sum(max(0, (f["properties"]["mag"] - 3) * 15) for f in features if f["properties"].get("mag"))
            damped = min(100.0, sev * 0.55)
            quakes = [{"title": f["properties"]["title"], "magnitude": f["properties"]["mag"]} for f in features[:10]]
            logger.debug("EARTHQUAKE [%s] %d events (mag>=4), severity_sum=%.1f → score=%.2f",
                          country, len(features), sev, damped)
            return {"score": round(damped, 2), "detail": quakes}
        except Exception as e:
            logger.warning("EARTHQUAKE [%s] fetch failed: %s", country, e)
            return {"score": 0, "detail": [{"error": str(e)}]}

    def _fetch_disasters(self, country: str) -> dict:
        if not feedparser:
            return {"score": 0, "detail": []}
        try:
            logger.debug("GDACS: fetching RSS feed for country=%s", country)
            feed = feedparser.parse("https://www.gdacs.org/xml/rss.xml")
            relevant = [
                e for e in feed.entries
                if _gdacs_text_matches_country(
                    (e.get("title", "") + " " + e.get("summary", "")),
                    country,
                )
            ]
            alerts = [{"title": e.get("title", ""), "summary": e.get("summary", "")[:200]} for e in relevant[:5]]
            logger.debug("GDACS [%s] %d total entries, %d matched country → score=%.2f",
                          country, len(feed.entries), len(relevant), min(100, len(relevant) * 25))
            return {"score": round(min(100, len(relevant) * 25), 2), "detail": alerts}
        except Exception as e:
            logger.warning("GDACS [%s] fetch failed: %s", country, e)
            return {"score": 0, "detail": [{"error": str(e)}]}

    def _fetch_geo_news(self, country: str) -> dict:
        if not feedparser:
            return {"score": 0, "detail": []}
        try:
            def _rss(q: str) -> list:
                url = f"https://news.google.com/rss/search?q={quote(q)}&hl=en-US&gl=US&ceid=US:en"
                feed = feedparser.parse(url)
                return list(feed.entries or [])

            queries = (
                f"{country} (war OR conflict OR military OR invasion OR sanctions)",
                f"{country} (border OR export ban OR geopolitical OR NATO OR missile)",
            )
            seen: set[str] = set()
            articles: list = []
            for q in queries:
                logger.debug("GEO_NEWS: fetching Google News RSS for query='%s'", q)
                for e in _rss(q)[:25]:
                    t = (e.get("title") or "").strip()
                    if not t or t in seen:
                        continue
                    seen.add(t)
                    articles.append(e)
                if len(articles) >= 16:
                    break
            articles = articles[:18]

            def _blob(a) -> str:
                return ((a.get("title") or "") + " " + (a.get("summary") or "")).lower()

            war_hits = sum(1 for a in articles if any(kw in _blob(a) for kw in WAR_CONFLICT_KEYWORDS))
            sec_hits = sum(
                1 for a in articles
                if any(kw in _blob(a) for kw in GEO_NEGATIVE_KEYWORDS)
                and not any(kw in _blob(a) for kw in WAR_CONFLICT_KEYWORDS)
            )
            raw = war_hits * 14.0 + sec_hits * 5.0
            score = 0.0 if not articles else min(100.0, raw)
            news = [{"title": a.get("title", ""), "source": a.get("source", {}).get("title", "")} for a in articles[:5]]
            logger.debug("GEO_NEWS [%s] %d articles, war=%d sec=%d → score=%.2f",
                          country, len(articles), war_hits, sec_hits, score)
            return {"score": round(score, 2), "detail": news}
        except Exception as e:
            logger.warning("GEO_NEWS [%s] fetch failed: %s", country, e)
            return {"score": 0, "detail": [{"error": str(e)}]}

    # ══════════════════════════════════════════════════════════════════
    #  PERFORMANCE RISK — from PO data (static)
    # ══════════════════════════════════════════════════════════════════

    def get_performance_risk(self, supplier_id: str) -> dict:
        """Calculate performance risk from PO data for one supplier."""
        info = self._get_supplier_info(supplier_id)
        if not info:
            return {"error": f"Supplier {supplier_id} not found"}

        po = self._enriched_po
        sid = str(supplier_id)
        sup_po = po[po["supplier_id"].astype(str) == sid]
        if sup_po.empty:
            return {**info, "error": "No PO data"}

        avg_delay = float(sup_po["delivery_delay_days"].mean()) if sup_po["delivery_delay_days"].notna().any() else 0
        avg_quality = float(pd.to_numeric(sup_po["quality_score"], errors="coerce").mean()) if "quality_score" in sup_po.columns else 100
        avg_fill = float(sup_po["fill_rate_pct"].mean()) if sup_po["fill_rate_pct"].notna().any() else 100
        avg_rej = float(sup_po["rejection_rate_pct"].mean()) if sup_po["rejection_rate_pct"].notna().any() else 0

        logger.info("PERF [%s] raw metrics: %d POs, delay=%.2fd, quality=%.2f, fill=%.2f%%, rej=%.2f%%",
                     supplier_id, len(sup_po), avg_delay, avg_quality, avg_fill, avg_rej)

        delivery_risk = min(100, max(0, max(avg_delay, 0) * 9.0 + max(-avg_delay, 0) * 1.0))
        quality_risk = min(100, max(0, (89 - avg_quality) * 20))
        fill_rate_risk = min(100, max(0, (89 - avg_fill) * 20))
        rejection_risk = min(100, max(0, (avg_rej - 10) * 20))

        components = {
            "delivery_risk": round(delivery_risk, 2),
            "quality_risk": round(quality_risk, 2),
            "fill_rate_risk": round(fill_rate_risk, 2),
            "rejection_risk": round(rejection_risk, 2),
        }
        w = {"delivery_risk": 0.38, "quality_risk": 0.30, "fill_rate_risk": 0.17, "rejection_risk": 0.15}
        composite = round(sum(components[k] * w[k] for k in w), 2)
        levels = _get_performance_risk_levels()

        logger.info("PERF [%s] scores: delivery=%.1f, quality=%.1f, fill=%.1f, rejection=%.1f → composite=%.2f (%s)",
                     supplier_id, delivery_risk, quality_risk, fill_rate_risk, rejection_risk,
                     composite, _risk_level(composite, levels))

        return {
            **info,
            "po_count": len(sup_po),
            "avg_delivery_delay_days": round(avg_delay, 2),
            "avg_quality_score": round(avg_quality, 2),
            "avg_fill_rate_pct": round(avg_fill, 2),
            "avg_rejection_rate_pct": round(avg_rej, 2),
            "components": components,
            "performance_risk_score": composite,
            "performance_risk_level": _risk_level(composite, levels),
        }

    # ══════════════════════════════════════════════════════════════════
    #  DEPENDENCY RISK — from PO data (static)
    # ══════════════════════════════════════════════════════════════════

    def get_dependency_risk(self, supplier_id: str) -> dict:
        """Calculate dependency risk from PO data for one supplier."""
        info = self._get_supplier_info(supplier_id)
        if not info:
            return {"error": f"Supplier {supplier_id} not found"}

        po = self._enriched_po
        sid = str(supplier_id)
        sup_po = po[po["supplier_id"].astype(str) == sid]
        if sup_po.empty:
            return {**info, "error": "No PO data"}

        total_spend = pd.to_numeric(po["po_value"], errors="coerce").sum()
        sup_spend = pd.to_numeric(sup_po["po_value"], errors="coerce").sum()
        spend_share = (sup_spend / total_spend * 100) if total_spend > 0 else 0
        spend_conc = min(100, spend_share * 12)
        logger.debug("DEP [%s] spend: supplier=%.0f / total=%.0f → share=%.2f%%, conc_score=%.1f",
                      supplier_id, sup_spend, total_spend, spend_share, spend_conc)

        mat_col = "material_code"
        ss_scale = float(self.proxy_cfg.get("single_source_scale", 11))
        geo_scale = float(self.proxy_cfg.get("geographic_concentration_scale", 3.4))
        mat_sup_counts = po.groupby(mat_col)["supplier_id"].nunique()
        materials = sup_po[mat_col].unique()
        if len(materials) > 0:
            alt_counts = [mat_sup_counts.get(m, 1) for m in materials]
            mat_single = min(100, max(0, (12 - np.mean(alt_counts)) * ss_scale))
        else:
            mat_single = 0

        merged_country = po.merge(self.supplier_master[["supplier_id", "country"]], on="supplier_id", how="left")
        country_spend = merged_country.groupby("country")["po_value"].sum()
        c = info["country"]
        c_share = (country_spend.get(c, 0) / total_spend * 100) if total_spend > 0 else 0
        geo_conc = min(100, c_share * geo_scale)

        sup_po_copy = sup_po.copy()
        sup_po_copy["po_date"] = pd.to_datetime(sup_po_copy["po_date"], errors="coerce")
        sup_po_copy["month"] = sup_po_copy["po_date"].dt.to_period("M")
        monthly = sup_po_copy.groupby("month")["po_value"].sum()
        if len(monthly) >= 2 and monthly.mean() > 0:
            cv = float(monthly.std() / monthly.mean())
            spend_vol = min(100, cv * 25)
        else:
            spend_vol = 30.0

        sup_po_copy["shipment_date"] = pd.to_datetime(sup_po_copy["shipment_date"], errors="coerce")
        sup_po_copy["arrival_date"] = pd.to_datetime(sup_po_copy["arrival_date"], errors="coerce")
        lt = (sup_po_copy["arrival_date"] - sup_po_copy["shipment_date"]).dt.days
        avg_lt = float(lt.mean()) if lt.notna().any() else 15
        lt_risk = min(100, max(0, avg_lt * 1.5))

        components = {
            "spend_concentration_risk": round(spend_conc, 2),
            "material_single_source_risk": round(mat_single, 2),
            "geographic_concentration_risk": round(geo_conc, 2),
            "spend_volatility_risk": round(spend_vol, 2),
            "lead_time_risk": round(lt_risk, 2),
        }
        dw = self.proxy_cfg.get("dependency_risk_weights") or {}
        w = {
            "spend_concentration_risk": float(dw.get("spend_concentration_risk", 0.20)),
            "material_single_source_risk": float(dw.get("material_single_source_risk", 0.32)),
            "geographic_concentration_risk": float(dw.get("geographic_concentration_risk", 0.30)),
            "spend_volatility_risk": float(dw.get("spend_volatility_risk", 0.10)),
            "lead_time_risk": float(dw.get("lead_time_risk", 0.08)),
        }
        levels = _get_dependency_risk_levels()
        composite = round(sum(components[k] * w[k] for k in w), 2)

        logger.info("DEP [%s] raw: spend_share=%.2f%%, materials=%d, lt=%.1fd, cv=%.3f",
                     supplier_id, spend_share, len(materials), avg_lt,
                     float(monthly.std() / monthly.mean()) if len(monthly) >= 2 and monthly.mean() > 0 else 0)
        logger.info("DEP [%s] scores: spend=%.1f, mat_single=%.1f, geo=%.1f, vol=%.1f, lt=%.1f → composite=%.2f (%s)",
                     supplier_id, spend_conc, mat_single, geo_conc, spend_vol, lt_risk,
                     composite, _risk_level(composite, levels))

        return {
            **info,
            "spend_share_pct": round(spend_share, 2),
            "materials_supplied": list(materials),
            "avg_lead_time_days": round(avg_lt, 1),
            "components": components,
            "dependency_risk_score": composite,
            "dependency_risk_level": _risk_level(composite, levels),
        }

    # ══════════════════════════════════════════════════════════════════
    #  ALL RISKS — combined
    # ══════════════════════════════════════════════════════════════════

    def get_all_risks(self, supplier_id: str) -> dict:
        """Get all 4 risk types + overall for one supplier. Financial + geo fetched live."""
        logger.info("ALL_RISKS [%s] starting — fetching performance, financial, geopolitical, dependency", supplier_id)
        perf = self.get_performance_risk(supplier_id)
        fin = self.get_financial_risk(supplier_id)
        geo = self.get_geopolitical_risk(supplier_id=supplier_id)
        dep = self.get_dependency_risk(supplier_id)

        scores = {}
        w = _live_overall_pillar_weights()

        for key, result, score_key in [
            ("performance", perf, "performance_risk_score"),
            ("financial", fin, "financial_risk_score"),
            ("geopolitical", geo, "geopolitical_risk_score"),
            ("dependency", dep, "dependency_risk_score"),
        ]:
            val = result.get(score_key)
            if val is not None:
                scores[key] = float(val)

        if scores:
            tw = sum(w[k] for k in scores)
            overall = round(sum(scores[k] * (w[k] / tw) for k in scores), 2)
        else:
            overall = None

        logger.info("ALL_RISKS [%s] individual: perf=%.1f, fin=%.1f, geo=%.1f, dep=%.1f → overall=%.2f (%s)",
                     supplier_id,
                     scores.get("performance", 0), scores.get("financial", 0),
                     scores.get("geopolitical", 0), scores.get("dependency", 0),
                     overall or 0,
                     _overall_risk_level_from_score(overall) if overall is not None else "N/A")

        return {
            "supplier_id": supplier_id,
            "supplier_name": perf.get("supplier_name", ""),
            "country": perf.get("country", ""),
            "performance": perf,
            "financial": fin,
            "geopolitical": geo,
            "dependency": dep,
            "overall_risk_score": overall,
            "overall_risk_level": _overall_risk_level_from_score(overall) if overall is not None else "DATA_UNAVAILABLE",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }


# ── Quick test ────────────────────────────────────────────────────────
if __name__ == "__main__":
    from analytics.logging_config import setup_logging
    setup_logging()
    engine = RiskEngine()

    print("\n=== Available suppliers (first 5) ===")
    for s in engine.get_available_suppliers()[:5]:
        print(f"  {s['supplier_id']} — {s['supplier_name']} ({s['country']})")

    print("\n=== Available countries ===")
    print(f"  {engine.get_available_countries()}")

    test_id = "V003"
    print(f"\n=== Financial risk for {test_id} (LIVE) ===")
    fr = engine.get_financial_risk(test_id)
    print(json.dumps(fr, indent=2, default=str))

    print(f"\n=== Geopolitical risk for {test_id} (LIVE) ===")
    gr = engine.get_geopolitical_risk(supplier_id=test_id)
    print(json.dumps(gr, indent=2, default=str))

    print(f"\n=== Performance risk for {test_id} ===")
    pr = engine.get_performance_risk(test_id)
    print(json.dumps(pr, indent=2, default=str))

    print(f"\n=== Dependency risk for {test_id} ===")
    dr = engine.get_dependency_risk(test_id)
    print(json.dumps(dr, indent=2, default=str))
