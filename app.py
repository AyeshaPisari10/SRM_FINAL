"""
Supply Risk Management — API Server
Run:   python3 app.py
API:   http://localhost:5050 (override with SRM_API_PORT)
UI:    Vite dev server (port in dashboard/vite.config.js → FRONTEND_DEV_PORT, or SRM_DASHBOARD_PORT)
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
os.chdir(_HERE)

try:
    from dotenv import load_dotenv
    load_dotenv(_HERE / ".env")
except ImportError:
    pass

from analytics.logging_config import setup_logging  # noqa: E402
setup_logging()

from flask import Flask, Response, jsonify, request, stream_with_context  # noqa: E402
from analytics import events_outbound  # noqa: E402
from analytics.logging_context import get_correlation_id, new_correlation_id, set_correlation_id  # noqa: E402
from analytics import ai_input  # noqa: E402
from analytics import ai_intent  # noqa: E402
from analytics import alternate_engine  # noqa: E402
from analytics import alert_rag_memo  # noqa: E402
from analytics import alternate_ranking  # noqa: E402
from analytics import auto_alerts  # noqa: E402
from analytics import azure_llm  # noqa: E402
from analytics import metrics_api  # noqa: E402
from analytics import nl_analytics  # noqa: E402
from analytics import langgraph_orchestrator  # noqa: E402
from analytics import rag_ingest  # noqa: E402
from analytics import rate_limit  # noqa: E402
from analytics import rag_store  # noqa: E402
from analytics import srm_scheduler  # noqa: E402
from analytics import srm_store  # noqa: E402
from analytics import supplier_risk_diff  # noqa: E402
from analytics import warehouse_mirror  # noqa: E402
from analytics.risk_api import RiskEngine  # noqa: E402

logger = logging.getLogger(__name__)


def _lifecycle_status_from_alert_row(ar: dict) -> str:
    st = str(ar.get("status") or "").strip().lower()
    return "RESOLVED" if st == "closed" else "PENDING"


def _alert_risk_context_dict(ar: dict) -> dict | None:
    raw = ar.get("risk_context_json")
    if isinstance(raw, str) and raw.strip():
        try:
            o = json.loads(raw)
            return o if isinstance(o, dict) else None
        except json.JSONDecodeError:
            return None
    rc = ar.get("risk_context")
    return rc if isinstance(rc, dict) else None


def _enrich_alert_list_row(
    srm_root: Path,
    ar: dict,
    *,
    overview_by_id: dict[str, dict] | None = None,
    trend_cache: dict[str, dict] | None = None,
    include_priority: bool = False,
) -> dict:
    out = dict(ar)
    out["lifecycle_status"] = _lifecycle_status_from_alert_row(ar)
    if not include_priority or overview_by_id is None:
        return out
    sid = str(ar.get("supplier_id") or "").strip()
    risk: float | None = None
    if sid:
        row = overview_by_id.get(sid)
        if row is not None:
            try:
                risk = float(row.get("overall_risk_score")) if row.get("overall_risk_score") is not None else None
            except (TypeError, ValueError):
                risk = None
    if risk is None:
        ctxd = _alert_risk_context_dict(ar)
        if ctxd:
            v = ctxd.get("overall_risk_score") or ctxd.get("risk_score")
            try:
                risk = float(v) if v is not None else None
            except (TypeError, ValueError):
                risk = None
    tf = 1.0
    td = None
    if sid and trend_cache is not None:
        if sid not in trend_cache:
            trend_cache[sid] = srm_store.supplier_snapshot_trend_metrics(srm_root, sid, limit_points=30)
        tm = trend_cache[sid]
        td = tm.get("trend_direction")
        if td == "worsening":
            tf = 1.15
        elif td == "stable":
            tf = 1.02
        elif td == "improving":
            tf = 0.92
        else:
            tf = 1.0
        out["priority_trend_factor"] = round(tf, 4)
        out["trend_direction"] = td
    if risk is not None:
        out["priority_risk_score"] = round(risk, 4)
        out["priority_score"] = round(risk * tf, 4)
    return out


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


_RAG_MEMORY_SOURCES = frozenset({"decision_memory", "alert_memory", "alert_decisions"})
def _split_methodology_rag_hits(hits: list[dict]) -> tuple[str | None, str | None]:
    """Separate methodology/knowledge chunks from alert/decision memory for labeled LLM context."""
    meth_lines: list[str] = []
    mem_lines: list[str] = []
    for h in hits:
        src = str(h.get("source") or "")
        frag = f"[{src}:{h.get('chunk_key')}]\n{h.get('body', '')}"
        if src in _RAG_MEMORY_SOURCES:
            mem_lines.append(frag)
        else:
            meth_lines.append(frag)
    m = "\n\n---\n\n".join(meth_lines) if meth_lines else None
    c = "\n\n---\n\n".join(mem_lines) if mem_lines else None
    return m, c


def _rag_weight_memory(sources: list[str] | None) -> bool:
    """Boost decision-memory chunks when case-law sources are in scope."""
    if sources is None:
        return True
    return any(s in _RAG_MEMORY_SOURCES for s in sources)


def _rag_sources_for_methodology(body: dict) -> list[str] | None:
    """
    Default RAG sources: methodology + knowledge only (exclude alert_decisions).
    Set include_alert_cases or include_alert_decisions true to search all ingested sources.
    Or pass rag_sources: ['methodology', 'knowledge', 'alert_decisions'] explicitly.
    """
    if body.get("include_alert_cases") or body.get("include_alert_decisions"):
        return None
    raw = body.get("rag_sources")
    if isinstance(raw, list) and raw:
        return [str(x).strip() for x in raw if str(x).strip()]
    return ["methodology", "knowledge"]


def _portfolio_facts_for_llm(body: dict) -> dict:
    """Bounded aggregate JSON for a single portfolio LLM call."""
    data = _build_overview()
    rows: list = list(data.get("suppliers") or [])
    ids = body.get("supplier_ids")
    max_n = min(max(int(body.get("max_suppliers", 40) or 40), 1), 80)
    if ids:
        want = {str(x).strip() for x in ids}
        rows = [r for r in rows if str(r.get("supplier_id", "")).strip() in want]
    rows = rows[:max_n]

    def avg(key: str):
        nums = []
        for r in rows:
            v = r.get(key)
            if v is None:
                continue
            try:
                nums.append(float(v))
            except (TypeError, ValueError):
                continue
        return round(sum(nums) / len(nums), 4) if nums else None

    def level_hist(level_key: str) -> dict[str, int]:
        h: dict[str, int] = {}
        for r in rows:
            lv = str(r.get(level_key) or "").strip().upper() or "UNKNOWN"
            h[lv] = h.get(lv, 0) + 1
        return h

    scored = sorted(
        rows,
        key=lambda r: float(r.get("overall_risk_score") or -1),
        reverse=True,
    )[:15]
    top = [
        {
            "supplier_id": r.get("supplier_id"),
            "supplier_name": r.get("supplier_name"),
            "country": r.get("country"),
            "overall_risk_score": r.get("overall_risk_score"),
            "overall_risk_level": r.get("overall_risk_level"),
        }
        for r in scored
    ]

    return {
        "correlation_id": get_correlation_id(),
        "supplier_sample_size": len(rows),
        "summary": data.get("summary"),
        "averages": {
            "overall_risk_score": avg("overall_risk_score"),
            "performance_risk_score": avg("performance_risk_score"),
            "financial_risk_score": avg("financial_risk_score"),
            "geopolitical_risk_score": avg("geopolitical_risk_score"),
            "dependency_risk_score": avg("dependency_risk_score"),
        },
        "level_counts_overall": level_hist("overall_risk_level"),
        "top_risk_suppliers": top,
        "note": "Facts are from the current overview snapshot only; not live market pulls unless refreshed separately.",
    }


app = Flask(__name__)

srm_store.init_db(_HERE)


@app.before_request
def _srm_correlation_before():
    incoming = request.headers.get("X-Correlation-ID") or request.headers.get("X-Request-ID")
    if incoming and str(incoming).strip():
        set_correlation_id(str(incoming).strip()[:128])
    else:
        new_correlation_id()


@app.before_request
def _srm_rate_limit_before():
    if request.method == "OPTIONS":
        return None
    try:
        lim = int(os.environ.get("SRM_RATE_LIMIT_PER_MINUTE", "0") or 0)
    except ValueError:
        lim = 0
    if lim <= 0:
        return None
    fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    ip = fwd or (request.remote_addr or "unknown")
    if request.path == "/api/risk":
        if not rate_limit.check_rate_limit(f"api_risk:{ip}", lim, 60.0):
            return jsonify({"error": "rate_limit_exceeded", "retry_after_sec": 60}), 429
    if "/alternates" in request.path and request.args.get("full_pipeline") in ("1", "true", "yes"):
        alt_lim = max(1, lim // 3) if lim >= 3 else lim
        if not rate_limit.check_rate_limit(f"alt_pipe:{ip}", alt_lim, 60.0):
            return jsonify({"error": "rate_limit_exceeded", "retry_after_sec": 60}), 429
    return None


@app.after_request
def _srm_correlation_after(resp):
    cid = get_correlation_id()
    if cid:
        resp.headers["X-Correlation-ID"] = cid
    return resp

try:
    from flask_cors import CORS
    CORS(app)
except ImportError:
    @app.after_request
    def _cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
        return resp

engine = RiskEngine(srm_root=_HERE)

# Pre-compute overview data (performance + dependency from PO; financial/geo are live)
_overview_cache: dict | None = None
_overview_cache_ts: float | None = None


def _safe(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return round(float(v), 2)
    return v


def _safe_level(v) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (ValueError, TypeError):
        pass
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "") else s


def _csv_lookup(path: Path, id_col: str = "supplier_id") -> dict[str, dict]:
    """supplier_id -> row dict; IDs normalized to str (fixes merge misses)."""
    if not path.exists():
        return {}
    df = pd.read_csv(path)
    if id_col not in df.columns:
        return {}
    df = df.copy()
    df[id_col] = df[id_col].map(lambda x: str(x).strip() if x is not None and str(x).strip() != "nan" else "")
    df = df[df[id_col] != ""]
    df = df.drop_duplicates(subset=[id_col], keep="last")
    return df.set_index(id_col).to_dict(orient="index")


_overall_risk_levels_cache: dict[str, dict[str, float]] | None = None
_overall_blend_weights_cache: dict[str, float] | None = None


def _get_overall_blend_weights() -> dict[str, float]:
    """Pillar weights for overall blend — aligned with analytics/config/po_analytics_rules.json overall_risk.weights."""
    global _overall_blend_weights_cache
    if _overall_blend_weights_cache is not None:
        return _overall_blend_weights_cache
    path = _HERE / "analytics" / "config" / "po_analytics_rules.json"
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)
        ow = rules.get("overall_risk", {}).get("weights")
        if isinstance(ow, dict) and ow:
            _overall_blend_weights_cache = {
                "performance": float(ow.get("performance", 0.30)),
                "financial": float(ow.get("financial", 0.25)),
                "geopolitical": float(ow.get("geopolitical", 0.20)),
                "dependency": float(ow.get("dependency", 0.25)),
            }
            return _overall_blend_weights_cache
    except Exception:
        pass
    _overall_blend_weights_cache = {
        "performance": 0.30, "financial": 0.25, "geopolitical": 0.20, "dependency": 0.25,
    }
    return _overall_blend_weights_cache


def _get_overall_risk_levels_from_config() -> dict[str, dict[str, float]]:
    """Same bands as analytics pipeline (`overall_risk.risk_levels` in po_analytics_rules.json)."""
    global _overall_risk_levels_cache
    if _overall_risk_levels_cache is not None:
        return _overall_risk_levels_cache
    path = _HERE / "analytics" / "config" / "po_analytics_rules.json"
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)
        lv = rules.get("overall_risk", {}).get("risk_levels")
        if isinstance(lv, dict) and lv:
            _overall_risk_levels_cache = lv
            return _overall_risk_levels_cache
    except Exception:
        pass
    _overall_risk_levels_cache = {
        "LOW": {"min": 0, "max": 22},
        "MEDIUM": {"min": 22, "max": 31.25},
        "HIGH": {"min": 31.25, "max": 34},
        "CRITICAL": {"min": 34, "max": 100.001},
    }
    return _overall_risk_levels_cache


def _overall_level_from_score(score: float) -> str:
    levels = _get_overall_risk_levels_from_config()
    for name in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        b = levels.get(name)
        if not b:
            continue
        lo, hi = float(b["min"]), float(b["max"])
        if lo <= score < hi:
            return name
    return "CRITICAL"


def _blend_overall(p, f, g, d) -> tuple[float | None, str]:
    w = _get_overall_blend_weights()
    parts: dict[str, float] = {}
    if p is not None and not (isinstance(p, float) and np.isnan(p)):
        parts["performance"] = float(p)
    if f is not None and not (isinstance(f, float) and np.isnan(f)):
        parts["financial"] = float(f)
    if g is not None and not (isinstance(g, float) and np.isnan(g)):
        parts["geopolitical"] = float(g)
    if d is not None and not (isinstance(d, float) and np.isnan(d)):
        parts["dependency"] = float(d)
    if not parts:
        return None, ""
    tw = sum(w[k] for k in parts)
    overall = round(sum(parts[k] * (w[k] / tw) for k in parts), 2)
    return overall, _overall_level_from_score(overall)


def _max_live_fin_geo_suppliers() -> int:
    try:
        return max(1, int(os.environ.get("SRM_LIVE_FIN_GEO_MAX_SUPPLIERS", "500") or 500))
    except ValueError:
        return 500


def _live_fetch_worker_count() -> int:
    """Parallel I/O workers for live fin/geo (bounded to avoid rate-limit storms)."""
    try:
        return max(2, min(32, int(os.environ.get("SRM_LIVE_FETCH_WORKERS", "14") or 14)))
    except ValueError:
        return 14


def _country_key_geo(country: Any) -> str:
    return str(country or "").strip().upper()


def _parse_supplier_ids_query() -> tuple[bool, set[str]]:
    """
    If the supplier_ids key is absent, returns (False, set()) — live scope = all suppliers (capped).
    If present (even empty), returns (True, ids) — empty means zero suppliers in scope.
    """
    if "supplier_ids" not in request.args:
        return False, set()
    parts: list[str] = []
    for v in request.args.getlist("supplier_ids"):
        for chunk in str(v).split(","):
            s = chunk.strip()
            if s:
                parts.append(s)
    return True, set(parts)


def _apply_fin_geo_result_to_row(row: dict, fin: dict | None, geo: dict | None) -> None:
    """Merge live fin/geo dicts into one supplier row and recompute overall."""
    if fin and not fin.get("error"):
        # Only overwrite when live produced a numeric score — else keep batch/CSV financial fields.
        fs = fin.get("financial_risk_score")
        if fs is not None and not (isinstance(fs, float) and np.isnan(fs)):
            row["financial_risk_score"] = _safe(fs)
            row["financial_risk_level"] = _safe_level(fin.get("financial_risk_level"))
            fcomp = fin.get("components") or {}
            row["fin_components"] = {k: _safe(v) for k, v in fcomp.items() if v is not None}
    if geo and not geo.get("error"):
        gs = geo.get("geopolitical_risk_score")
        if gs is not None and not (isinstance(gs, float) and np.isnan(gs)):
            row["geopolitical_risk_score"] = _safe(gs)
            row["geopolitical_risk_level"] = _safe_level(geo.get("geopolitical_risk_level"))
            gcomp = geo.get("components") or {}
            row["geo_components"] = {k: _safe(v) for k, v in gcomp.items() if v is not None}

    p, f, g, d = (
        row.get("performance_risk_score"),
        row.get("financial_risk_score"),
        row.get("geopolitical_risk_score"),
        row.get("dependency_risk_score"),
    )
    ov, ol = _blend_overall(p, f, g, d)
    if ov is not None:
        row["overall_risk_score"] = ov
        row["overall_risk_level"] = ol
    elif row.get("overall_risk_score") is not None:
        try:
            row["overall_risk_level"] = _overall_level_from_score(float(row["overall_risk_score"]))
        except (TypeError, ValueError):
            pass


def _apply_live_fin_geo_to_rows(rows: list[dict], scope_ids: set[str]) -> tuple[int, dict[str, Any]]:
    """
    Overwrite financial + geopolitical from live APIs for suppliers in scope (parallel I/O).
    Geopolitical calls are deduped by country (one live pull per country in scope).
    Returns (rows_updated, meta_extras).
    """
    row_by_sid = {str(r.get("supplier_id", "")).strip(): r for r in rows}
    scope_list = [s for s in sorted(scope_ids) if s in row_by_sid]
    workers = _live_fetch_worker_count()

    fin_by_sid: dict[str, dict | None] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(engine.get_financial_risk, sid): sid for sid in scope_list}
        for fut in as_completed(fut_map):
            sid = fut_map[fut]
            try:
                fin_by_sid[sid] = fut.result()
            except Exception:
                logger.exception("live financial fetch failed for %s", sid)
                fin_by_sid[sid] = None

    country_to_sids: dict[str, list[str]] = {}
    no_country_sids: list[str] = []
    for sid in scope_list:
        r = row_by_sid.get(sid)
        if not r:
            continue
        ck = _country_key_geo(r.get("country"))
        if ck:
            country_to_sids.setdefault(ck, []).append(sid)
        else:
            no_country_sids.append(sid)

    geo_by_country: dict[str, dict | None] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {}
        for ck in sorted(country_to_sids.keys()):

            def _geo_country(c: str = ck) -> dict:
                return engine.get_geopolitical_risk(country=c)

            fut_map[ex.submit(_geo_country)] = ck
        for fut in as_completed(fut_map):
            ck = fut_map[fut]
            try:
                geo_by_country[ck] = fut.result()
            except Exception:
                logger.exception("live geopolitical fetch failed for country=%s", ck)
                geo_by_country[ck] = None

    geo_by_sid_fallback: dict[str, dict | None] = {}
    if no_country_sids:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            fut_map = {ex.submit(engine.get_geopolitical_risk, sid): sid for sid in no_country_sids}
            for fut in as_completed(fut_map):
                sid = fut_map[fut]
                try:
                    geo_by_sid_fallback[sid] = fut.result()
                except Exception:
                    logger.exception("live geopolitical fetch failed for %s", sid)
                    geo_by_sid_fallback[sid] = None

    n = 0
    for sid in scope_list:
        row = row_by_sid[sid]
        fin = fin_by_sid.get(sid)
        ck = _country_key_geo(row.get("country"))
        if ck:
            geo = geo_by_country.get(ck)
        else:
            geo = geo_by_sid_fallback.get(sid)
        _apply_fin_geo_result_to_row(row, fin, geo)
        n += 1

    extras: dict[str, Any] = {
        "live_fetch_workers": workers,
        "live_fin_geo_scope_suppliers": len(scope_list),
        "live_geo_country_fetches": len(country_to_sids),
        "live_geo_supplier_fallback_fetches": len(no_country_sids),
    }
    logger.info(
        "Live fin/geo parallel: workers=%s scope=%s fin=%s geo_countries=%s geo_sid_fallback=%s",
        workers,
        len(scope_list),
        len(scope_list),
        len(country_to_sids),
        len(no_country_sids),
    )
    return n, extras


def _apply_batch_scores_to_rows(rows: list[dict]) -> None:
    """Merge analytics_output CSVs so map + Risk Analysis have fin/geo/overall without extra API calls."""
    out_dir = _HERE / "analytics_output"
    smap = _csv_lookup(out_dir / "supplier_risk_scores.csv")
    fmap = _csv_lookup(out_dir / "financial_risk.csv")
    gmap = _csv_lookup(out_dir / "geopolitical_risk.csv")

    merged_from = []
    if smap:
        merged_from.append("supplier_risk_scores.csv")
    if fmap:
        merged_from.append("financial_risk.csv")
    if gmap:
        merged_from.append("geopolitical_risk.csv")

    for row in rows:
        sid = str(row.get("supplier_id", "")).strip()
        sc = smap.get(sid) or {}
        fc = fmap.get(sid) or {}
        gc = gmap.get(sid) or {}

        if sc:
            row["overall_risk_score"] = _safe(sc.get("overall_risk_score"))
            row["overall_risk_level"] = _safe_level(sc.get("overall_risk_level"))
            row["financial_risk_score"] = _safe(sc.get("financial_risk_score"))
            row["financial_risk_level"] = _safe_level(sc.get("financial_risk_level"))
            row["geopolitical_risk_score"] = _safe(sc.get("geopolitical_risk_score"))
            row["geopolitical_risk_level"] = _safe_level(sc.get("geopolitical_risk_level"))

        if row.get("financial_risk_score") is None and fc.get("financial_risk_score") is not None:
            row["financial_risk_score"] = _safe(fc.get("financial_risk_score"))
            row["financial_risk_level"] = _safe_level(fc.get("financial_risk_level"))
        if row.get("geopolitical_risk_score") is None and gc.get("geopolitical_risk_score") is not None:
            row["geopolitical_risk_score"] = _safe(gc.get("geopolitical_risk_score"))
            row["geopolitical_risk_level"] = _safe_level(gc.get("geopolitical_risk_level"))

        _FIN_SUB = ("debt_risk", "liquidity_risk", "profitability_risk", "volatility_risk", "market_trend_risk", "news_sentiment_risk")
        _GEO_SUB = ("weather_severity_risk", "earthquake_risk", "disaster_alert_risk", "news_sentiment_risk")
        if fc:
            row["fin_components"] = {k: _safe(fc.get(k)) for k in _FIN_SUB if fc.get(k) is not None}
        if gc:
            row["geo_components"] = {k: _safe(gc.get(k)) for k in _GEO_SUB if gc.get(k) is not None}

        p, f, g, d = (
            row.get("performance_risk_score"),
            row.get("financial_risk_score"),
            row.get("geopolitical_risk_score"),
            row.get("dependency_risk_score"),
        )
        if row.get("overall_risk_score") is None:
            ov, ol = _blend_overall(p, f, g, d)
            if ov is not None:
                row["overall_risk_score"] = ov
                row["overall_risk_level"] = ol
        elif not row.get("overall_risk_level") and row.get("overall_risk_score") is not None:
            row["overall_risk_level"] = _overall_level_from_score(float(row["overall_risk_score"]))

    for row in rows:
        ov = row.get("overall_risk_score")
        if ov is None:
            continue
        try:
            row["overall_risk_level"] = _overall_level_from_score(float(ov))
        except (TypeError, ValueError):
            pass

    if merged_from:
        logger.info("Batch score merge: %s (%d supplier rows)", ", ".join(merged_from), len(rows))
    else:
        logger.warning(
            "No analytics_output CSVs found under %s — run: python3 -m analytics.run_analytics",
            out_dir,
        )


def _analytics_csv_write_enabled() -> bool:
    """Default on: set SRM_WRITE_ANALYTICS_CSV_ON_REFRESH=0 to skip writing disk CSVs on refresh."""
    v = (os.environ.get("SRM_WRITE_ANALYTICS_CSV_ON_REFRESH") or "1").strip().lower()
    return v not in ("0", "false", "no", "off")


def _write_overview_rows_to_analytics_csvs(rows: list[dict], out_dir: Path) -> dict[str, Any]:
    """
    Persist current overview fin/geo/overall (after live apply) to analytics_output/*.csv
    so batch files match the last dashboard refresh.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    fin_out: list[dict[str, Any]] = []
    geo_out: list[dict[str, Any]] = []
    scores_out: list[dict[str, Any]] = []

    for row in rows:
        sid = str(row.get("supplier_id", "")).strip()
        if not sid:
            continue
        name = str(row.get("supplier_name", "") or "")
        country = str(row.get("country", "") or "")
        fin = row.get("fin_components") if isinstance(row.get("fin_components"), dict) else {}
        gcomp = row.get("geo_components") if isinstance(row.get("geo_components"), dict) else {}

        fin_out.append({
            "supplier_id": sid,
            "supplier_name": name,
            "sm_country": country,
            "domain": "",
            "proxy_ticker": "NONE",
            "mapping_reason": "overview_refresh_snapshot",
            "debt_risk": fin.get("debt_risk"),
            "liquidity_risk": fin.get("liquidity_risk"),
            "profitability_risk": fin.get("profitability_risk"),
            "volatility_risk": fin.get("volatility_risk"),
            "market_trend_risk": fin.get("market_trend_risk"),
            "news_sentiment_risk": fin.get("news_sentiment_risk"),
            "financial_risk_score": row.get("financial_risk_score"),
            "financial_risk_level": row.get("financial_risk_level") or "",
            "data_source_yfinance": "OVERVIEW_REFRESH",
            "data_source_finnhub": "OVERVIEW_REFRESH",
            "finnhub_news_total": 0,
            "finnhub_news_negative": 0,
        })
        geo_out.append({
            "supplier_id": sid,
            "supplier_name": name,
            "sm_country": country,
            "weather_severity_risk": gcomp.get("weather_severity_risk"),
            "earthquake_risk": gcomp.get("earthquake_risk"),
            "disaster_alert_risk": gcomp.get("disaster_alert_risk"),
            "news_sentiment_risk": gcomp.get("news_sentiment_risk"),
            "geopolitical_risk_score": row.get("geopolitical_risk_score"),
            "geopolitical_risk_level": row.get("geopolitical_risk_level") or "",
            "data_source": "OVERVIEW_REFRESH",
            "live_weather_summary": "",
            "live_earthquake_count": 0,
            "live_disaster_count": 0,
            "live_news_count": 0,
        })
        scores_out.append({
            "supplier_id": sid,
            "supplier_name": name,
            "sm_country": country,
            "performance_risk_score": row.get("performance_risk_score"),
            "performance_risk_level": row.get("performance_risk_level") or "",
            "financial_risk_score": row.get("financial_risk_score"),
            "financial_risk_level": row.get("financial_risk_level") or "",
            "geopolitical_risk_score": row.get("geopolitical_risk_score"),
            "geopolitical_risk_level": row.get("geopolitical_risk_level") or "",
            "dependency_risk_score": row.get("dependency_risk_score"),
            "dependency_risk_level": row.get("dependency_risk_level") or "",
            "overall_risk_score": row.get("overall_risk_score"),
            "overall_risk_level": row.get("overall_risk_level") or "",
        })

    paths: dict[str, str] = {}
    for name, data in (
        ("financial_risk.csv", fin_out),
        ("geopolitical_risk.csv", geo_out),
        ("supplier_risk_scores.csv", scores_out),
    ):
        p = out_dir / name
        pd.DataFrame(data).to_csv(p, index=False)
        paths[name] = str(p)

    logger.info("Wrote analytics_output CSVs from overview refresh: %s", ", ".join(paths))
    return {"ok": True, "paths": paths, "rows": len(rows)}


def _level_from_band_cfg(score: float, levels: dict[str, dict[str, float]]) -> str:
    for name in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        b = levels.get(name)
        if not b:
            continue
        lo, hi = float(b["min"]), float(b["max"])
        if lo <= score < hi:
            return name
    return "CRITICAL"


def _backfill_financial_geopolitical_levels(rows: list[dict]) -> None:
    """If level is missing or DATA_UNAVAILABLE but a numeric score exists, assign band from config."""
    fin_path = _HERE / "analytics" / "config" / "financial_proxy_map.json"
    try:
        with open(fin_path, encoding="utf-8") as f:
            fin_lv = json.load(f).get("risk_levels") or {}
    except Exception:
        fin_lv = {}
    if not fin_lv:
        fin_lv = {
            "LOW": {"min": 0, "max": 20}, "MEDIUM": {"min": 20, "max": 40},
            "HIGH": {"min": 40, "max": 60}, "CRITICAL": {"min": 60, "max": 100.001},
        }
    from analytics.geopolitical_risk import GEO_RISK_LEVELS as geo_lv

    for row in rows:
        fs = row.get("financial_risk_score")
        fl = str(row.get("financial_risk_level") or "").strip().upper()
        if fs is not None and fl not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            try:
                row["financial_risk_level"] = _level_from_band_cfg(float(fs), fin_lv)
            except (TypeError, ValueError):
                pass
        gs = row.get("geopolitical_risk_score")
        gl = str(row.get("geopolitical_risk_level") or "").strip().upper()
        if gs is not None and gl not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            try:
                row["geopolitical_risk_level"] = _level_from_band_cfg(float(gs), geo_lv)
            except (TypeError, ValueError):
                pass


def _build_overview(
    *,
    live_fin_geo: bool | None = None,
    live_scope_explicit: bool = False,
    live_scope_ids: set[str] | None = None,
) -> dict:
    global _overview_cache, _overview_cache_ts
    try:
        ttl = int(os.environ.get("SRM_OVERVIEW_CACHE_TTL_SEC", "0") or 0)
    except ValueError:
        ttl = 0
    now = time.time()
    if (
        _overview_cache is not None
        and ttl > 0
        and _overview_cache_ts is not None
        and (now - _overview_cache_ts) < ttl
    ):
        return _overview_cache

    rows = []
    for _, r in engine.supplier_master.iterrows():
        sid = str(r["supplier_id"])
        perf = engine.get_performance_risk(sid)
        dep = engine.get_dependency_risk(sid)
        rows.append({
            "supplier_id": sid,
            "supplier_name": str(r.get("supplier_name", "")),
            "country": str(r.get("country", "")),
            "vendor_mco": str(r.get("vendor_mco", "")),
            "performance_risk_score": _safe(perf.get("performance_risk_score")),
            "performance_risk_level": perf.get("performance_risk_level", ""),
            "dependency_risk_score": _safe(dep.get("dependency_risk_score")),
            "dependency_risk_level": dep.get("dependency_risk_level", ""),
            "perf_components": perf.get("components", {}),
            "dep_components": dep.get("components", {}),
            "avg_delivery_delay_days": _safe(perf.get("avg_delivery_delay_days")),
            "avg_quality_score": _safe(perf.get("avg_quality_score")),
            "avg_fill_rate_pct": _safe(perf.get("avg_fill_rate_pct")),
            "avg_rejection_rate_pct": _safe(perf.get("avg_rejection_rate_pct")),
            "po_count": _safe(perf.get("po_count")),
            "spend_share_pct": _safe(dep.get("spend_share_pct")),
            "avg_lead_time_days": _safe(dep.get("avg_lead_time_days")),
            "materials_supplied": dep.get("materials_supplied", []),
        })

    sm = engine.supplier_master
    po = engine._enriched_po
    mm = engine.material_master

    po_mat = po.merge(mm.rename(columns={"material_code": "material"})[["material", "material_class", "material_subclass"]].drop_duplicates(),
                       left_on="material_code", right_on="material", how="left")
    sup_mats = po_mat.groupby("supplier_id").agg(
        materials=("material_code", lambda x: list(x.unique())),
        material_classes=("material_class", lambda x: list(x.dropna().unique())),
        material_subclasses=("material_subclass", lambda x: list(x.dropna().unique())),
    ).to_dict(orient="index")

    for row in rows:
        sid = row["supplier_id"]
        if sid in sup_mats:
            row["material_codes"] = sup_mats[sid]["materials"]
            row["material_classes"] = sup_mats[sid]["material_classes"]
            row["material_subclasses"] = sup_mats[sid]["material_subclasses"]
        else:
            row["material_codes"] = []
            row["material_classes"] = []
            row["material_subclasses"] = []
        row["overall_risk_score"] = None
        row["overall_risk_level"] = ""
        row["financial_risk_score"] = None
        row["financial_risk_level"] = ""
        row["geopolitical_risk_score"] = None
        row["geopolitical_risk_level"] = ""

    _apply_batch_scores_to_rows(rows)

    if live_fin_geo is None:
        live_fin_geo = not _env_truthy("SRM_DISABLE_LIVE_FIN_GEO")

    live_applied = 0
    live_extras: dict[str, Any] = {}
    if live_fin_geo:
        if not live_scope_explicit:
            scope = {str(r.get("supplier_id")) for r in rows if r.get("supplier_id")}
        else:
            scope = set(live_scope_ids or set())
        cap = _max_live_fin_geo_suppliers()
        if len(scope) > cap:
            scope = set(sorted(scope)[:cap])
            logger.warning("live fin/geo scope truncated to %d suppliers", cap)
        if scope:
            live_applied, live_extras = _apply_live_fin_geo_to_rows(rows, scope)
            logger.info("Live fin/geo: updated %d rows (scope=%d)", live_applied, len(scope))

    _backfill_financial_geopolitical_levels(rows)

    all_classes = sorted({c for r in rows for c in r.get("material_classes", []) if c and str(c) != "nan"})
    all_subclasses = sorted({c for r in rows for c in r.get("material_subclasses", []) if c and str(c) != "nan"})

    generated_at = datetime.now(timezone.utc).isoformat()
    _overview_cache = {
        "suppliers": rows,
        "summary": {
            "total_suppliers": len(rows),
            "total_countries": int(sm["country"].nunique()),
            "total_materials": int(mm["material_code"].nunique()),
            "countries": sorted(sm["country"].dropna().unique().tolist()),
            "material_classes": all_classes,
            "material_subclasses": all_subclasses,
        },
        "meta": {
            "overview_generated_at": generated_at,
            "refresh_scope": (
                "Operational & dependency scores from PO data (static until PO refresh). "
                "Financial and geopolitical are fetched live in parallel (bounded workers; geo once per country in scope) "
                "unless SRM_DISABLE_LIVE_FIN_GEO is set. Use supplier_ids + refresh=1 to limit live pulls to current filters. "
                "Batch CSV merge fills gaps before live overwrite."
            ),
            "live_fin_geo_applied": live_applied if live_fin_geo else 0,
            **(live_extras if live_fin_geo else {}),
        },
    }
    logger.info("Overview cache built: %d suppliers", len(rows))
    _overview_cache_ts = time.time()
    return _overview_cache


# ── Endpoints ────────────────────────────────────────────────────────

@app.route("/")
def api_root():
    """API has no HTML shell; browsers hitting the Flask port alone get a pointer to the UI."""
    return jsonify({
        "service": "Supply Risk Management API",
        "hint": "Open the React app (npm run dev in the dashboard/ folder), not this port, for the UI.",
        "examples": [
            "/api/filters",
            "/api/supplier/V001/alternates",
            "/api/store/status",
            "/api/ai/status",
            "/api/ai/rag/status",
            "/api/ai/rag/ingest (POST)",
            "/api/ai/methodology_qa/stream (POST, SSE)",
            "/api/ai/intent (POST)",
            "/api/ai/methodology_qa (POST)",
            "/api/ai/alternate_impact_narratives (POST)",
            "/api/ai/analyze (POST)",
            "/api/alerts/auto-scan (POST)",
            "/api/store/snapshots (GET)",
            "/api/store/snapshots/trend (GET)",
            "/api/store/snapshots/trend/daily (GET)",
            "/api/store/snapshots/cohort-trend (POST)",
            "/api/metrics/query (POST)",
            "/api/chat/analytics (POST) — NL → allow-listed metrics only",
            "/api/warehouse/status (GET)",
            "/api/alerts/<id> (PATCH workflow), /api/alerts/<id>/audit (GET)",
            "/api/alerts?include_priority=1&severity=critical&exclude_types=MANUAL (optional filters)",
            "/api/ai/runs/<id>?include_input=true (demo: curated_input)",
            "/api/supplier/V001/risk-diff (GET)",
            "/api/ai/portfolio_summary (POST)",
            "Header X-Correlation-ID for distributed tracing",
            "/api/supplier/V001/alternates?ranked=1&live_enrich_top=0",
        ],
    })


@app.route("/api/overview")
def overview():
    global _overview_cache, _overview_cache_ts
    do_refresh = bool(request.args.get("refresh"))
    _lf = request.args.get("live_fin_geo")
    if _lf is None:
        live_fin_geo = None
    else:
        live_fin_geo = str(_lf).strip().lower() in ("1", "true", "yes")
    live_scope_explicit, live_scope_ids = _parse_supplier_ids_query()
    if do_refresh:
        global _overall_risk_levels_cache, _overall_blend_weights_cache
        _overview_cache = None
        _overview_cache_ts = None
        _overall_risk_levels_cache = None
        _overall_blend_weights_cache = None
        logger.info("Overview cache cleared (refresh request)")
    data = _build_overview(
        live_fin_geo=live_fin_geo,
        live_scope_explicit=live_scope_explicit,
        live_scope_ids=live_scope_ids,
    )
    if do_refresh and _analytics_csv_write_enabled():
        try:
            csv_meta = _write_overview_rows_to_analytics_csvs(
                data.get("suppliers") or [],
                _HERE / "analytics_output",
            )
            data.setdefault("meta", {})["analytics_csv_write"] = csv_meta
        except Exception:
            logger.exception("analytics_output CSV write after overview refresh failed")
            data.setdefault("meta", {})["analytics_csv_write"] = {"ok": False, "error": "write_failed"}
    logger.info(
        "overview served suppliers=%s refresh=%s live_fin_geo=%s corr=%s",
        len(data.get("suppliers") or []),
        do_refresh,
        live_fin_geo,
        get_correlation_id(),
    )
    if do_refresh and _env_truthy("SRM_SNAPSHOT_ON_OVERVIEW_REFRESH"):
        n, cap = srm_store.insert_snapshots_from_rows(
            _HERE,
            data["suppliers"],
            source="overview_refresh",
            correlation_id=get_correlation_id(),
        )
        wh = warehouse_mirror.maybe_mirror_snapshots(_HERE, data["suppliers"], cap, "overview_refresh")
        data.setdefault("meta", {})["auto_snapshot"] = {"inserted": n, "captured_at": cap, "warehouse_mirror": wh}
        logger.info("auto_snapshot after overview refresh inserted=%s corr=%s", n, get_correlation_id())
    return jsonify(data)


@app.route("/api/export/risk-scores.csv")
def export_risk_scores_csv():
    """Download merged batch supplier risk scores as CSV (same data as dashboard overview)."""
    import csv
    from io import StringIO

    data = _build_overview()
    rows = data.get("suppliers") or []
    buf = StringIO()
    w = csv.writer(buf)
    w.writerow([
        "supplier_id",
        "supplier_name",
        "country",
        "overall_risk_score",
        "overall_risk_level",
        "performance_risk_score",
        "performance_risk_level",
        "financial_risk_score",
        "financial_risk_level",
        "geopolitical_risk_score",
        "geopolitical_risk_level",
        "dependency_risk_score",
        "dependency_risk_level",
    ])
    for r in rows:
        w.writerow([
            r.get("supplier_id"),
            r.get("supplier_name"),
            r.get("country"),
            r.get("overall_risk_score"),
            r.get("overall_risk_level"),
            r.get("performance_risk_score"),
            r.get("performance_risk_level"),
            r.get("financial_risk_score"),
            r.get("financial_risk_level"),
            r.get("geopolitical_risk_score"),
            r.get("geopolitical_risk_level"),
            r.get("dependency_risk_score"),
            r.get("dependency_risk_level"),
        ])
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="supplier-risk-scores.csv"'},
    )


@app.route("/api/filters/cascade", methods=["POST"])
def cascade_filters():
    """Given partial selections, return valid options per facet.

    Each facet's list is built from rows matching **all other** facets (AND), excluding
    that facet's own filter. So e.g. with only ``country`` set, supplier/material options
    narrow to that country while the country list still shows the full portfolio for easy switching.
    """
    body = request.json or {}
    sel_supplier = body.get("supplier_id")
    sel_country = body.get("country")
    sel_material = body.get("material_code")
    sel_material_class = body.get("material_class")
    sel_material_subclass = body.get("material_subclass")

    data = _build_overview()
    rows = data["suppliers"]

    def narrowed(skip: str | None = None):
        f = rows
        if skip != "supplier" and sel_supplier:
            f = [r for r in f if str(r["supplier_id"]).strip() == str(sel_supplier).strip()]
        if skip != "country" and sel_country:
            f = [r for r in f if r.get("country") == sel_country]
        if skip != "material_code" and sel_material:
            f = [r for r in f if sel_material in (r.get("material_codes") or [])]
        if skip != "material_class" and sel_material_class:
            f = [r for r in f if sel_material_class in (r.get("material_classes") or [])]
        if skip != "material_subclass" and sel_material_subclass:
            f = [r for r in f if sel_material_subclass in (r.get("material_subclasses") or [])]
        return f

    for_countries = narrowed("country")
    for_suppliers = narrowed("supplier")
    for_codes = narrowed("material_code")
    for_classes = narrowed("material_class")
    for_subclasses = narrowed("material_subclass")

    valid_countries = sorted(set(r["country"] for r in for_countries if r.get("country")))
    valid_supplier_ids = sorted({r["supplier_id"] for r in for_suppliers})

    valid_materials: set[str] = set()
    for r in for_codes:
        valid_materials.update(r.get("material_codes") or [])
    valid_classes: set[str] = set()
    for r in for_classes:
        valid_classes.update(r.get("material_classes") or [])
    valid_subclasses: set[str] = set()
    for r in for_subclasses:
        valid_subclasses.update(r.get("material_subclasses") or [])

    return jsonify({
        "suppliers": [
            {"supplier_id": r["supplier_id"], "supplier_name": r["supplier_name"], "country": r["country"]}
            for r in data["suppliers"]
            if r["supplier_id"] in valid_supplier_ids
        ],
        "countries": valid_countries,
        "material_codes": sorted(valid_materials),
        "material_classes": sorted(valid_classes),
        "material_subclasses": sorted(valid_subclasses),
    })


@app.route("/api/supplier/<supplier_id>/kpis")
def supplier_kpis(supplier_id):
    """All risk scores + components + raw KPIs for one supplier."""
    perf = engine.get_performance_risk(supplier_id)
    dep = engine.get_dependency_risk(supplier_id)
    return jsonify({
        "performance": perf,
        "dependency": dep,
    })


@app.route("/api/supplier/<supplier_id>/risk-diff", methods=["GET"])
def supplier_risk_diff_route(supplier_id: str):
    """Compare newest vs previous stored snapshot: score deltas and driver/component changes."""
    lim = min(int(request.args.get("limit_points", 30) or 30), 500)
    out = supplier_risk_diff.supplier_risk_diff(_HERE, str(supplier_id).strip(), limit_points=lim)
    if out.get("error") == "insufficient_snapshot_history":
        return jsonify(out), 404
    if out.get("error"):
        return jsonify(out), 400
    return jsonify(out)


@app.route("/api/supplier/<supplier_id>/alternates")
def supplier_alternates(supplier_id):
    """
    Suppliers sharing materials with the focal supplier.
    Query: full_pipeline=1 — filter by batch overall, rank, live-enrich capped set, blended score.
    explain=1 — optional LLM narrative (requires Azure LLM).
    Legacy: ranked=1|0, live_enrich_top=N (0–5) for light live top-N only.
    """
    mc = request.args.get("material_code")
    mc = str(mc).strip() if mc else None
    lim = min(int(request.args.get("limit", 50)), 200)
    ranked = str(request.args.get("ranked", "1")).strip().lower() in ("1", "true", "yes")
    live_top = min(max(int(request.args.get("live_enrich_top", "0") or 0), 0), 5)
    full_pipe = str(request.args.get("full_pipeline", "0")).strip().lower() in ("1", "true", "yes")
    want_explain = str(request.args.get("explain", "0")).strip().lower() in ("1", "true", "yes")
    sid = str(supplier_id).strip()

    if full_pipe:
        data = _build_overview()
        by_id = {str(r.get("supplier_id")): r for r in data.get("suppliers") or []}
        or_max = None
        try:
            if request.args.get("overall_risk_max") is not None:
                or_max = float(request.args.get("overall_risk_max"))
        except (TypeError, ValueError):
            or_max = None
        live_cap = None
        try:
            if request.args.get("live_cap") is not None:
                live_cap = int(request.args.get("live_cap"))
        except (TypeError, ValueError):
            live_cap = None
        out = alternate_engine.evaluate_alternates_full_pipeline(
            engine,
            _HERE,
            sid,
            material_code=mc,
            limit=lim,
            overview_by_id=by_id,
            overall_risk_max=or_max,
            live_cap=live_cap,
        )
        out["ranking"] = {"enabled": True, "mode": "full_pipeline"}
        if want_explain and out.get("alternates"):
            out["ai_explanation"] = alternate_engine.explain_alternates_agent(
                out["alternates"][:7], sid, overview_by_id=by_id
            )
        return jsonify(out)

    out = engine.get_alternate_suppliers(supplier_id, material_code=mc, limit=lim)
    by_id: dict[str, dict] = {}

    if ranked and out.get("alternates"):
        data = _build_overview()
        by_id = {str(r.get("supplier_id")): r for r in data.get("suppliers") or []}
        focal_row = by_id.get(sid)
        preferred = srm_store.preferred_alternate_ids_for_focal(_HERE, sid, limit=80)
        out["alternates"] = alternate_ranking.rank_alternates(
            _HERE, sid, focal_row, list(out["alternates"]), by_id, user_preferred_alternate_ids=preferred
        )
        out["ranking"] = {
            "enabled": True,
            "config": alternate_ranking.load_rank_config(_HERE).get("weights"),
        }
    else:
        out["ranking"] = {"enabled": False}

    if live_top > 0 and out.get("alternates"):
        head, tail = out["alternates"][:live_top], out["alternates"][live_top:]
        enriched: list[dict] = []
        for a in head:
            aid = str(a.get("supplier_id") or "").strip()
            row = dict(a)
            try:
                row["live_risk"] = engine.get_all_risks(aid)
            except Exception as e:
                logger.exception("live_enrich alternates %s", aid)
                row["live_risk"] = {"error": str(e)}
            enriched.append(row)
        out["alternates"] = enriched + [dict(x) for x in tail]
        out["live_enrich"] = {"top_n": live_top}

    if want_explain and out.get("alternates"):
        if not by_id:
            data = _build_overview()
            by_id = {str(r.get("supplier_id")): r for r in data.get("suppliers") or []}
        out["ai_explanation"] = alternate_engine.explain_alternates_agent(
            out["alternates"][:7], sid, overview_by_id=by_id
        )

    return jsonify(out)


@app.route("/api/supplier/<supplier_id>/tracked-alternate", methods=["GET", "POST"])
def supplier_tracked_alternate(supplier_id: str):
    """Record or list user-accepted alternates in SQLite (tracked_alternate_selections). Body note e.g. accepted_solution."""
    focal = str(supplier_id).strip()
    if not focal:
        return jsonify({"error": "supplier_id required"}), 400
    if request.method == "GET":
        rows = srm_store.list_tracked_alternates_for_focal(_HERE, focal)
        return jsonify({"focal_supplier_id": focal, "tracked": rows})
    body = request.json or {}
    alt = str(body.get("alternate_supplier_id") or "").strip()
    if not alt:
        return jsonify({"error": "alternate_supplier_id required"}), 400
    try:
        out = srm_store.record_tracked_alternate(
            _HERE,
            focal,
            alt,
            material_code=body.get("material_code"),
            note=body.get("note"),
        )
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


def _load_methodology_dict() -> dict:
    """Formulas, weights, levels from config files (shared by /api/methodology and AI tools)."""
    cfg_path = _HERE / "analytics" / "config" / "po_analytics_rules.json"
    proxy_path = _HERE / "analytics" / "config" / "financial_proxy_map.json"
    with open(cfg_path) as f:
        rules = json.load(f)
    with open(proxy_path) as f:
        proxy = json.load(f)

    fw = proxy["financial_risk_weights"]
    dep_r = rules["dependency_risk"]
    dep_w = dep_r["weights"]
    ss = dep_r.get("single_source_scale", 11)
    gcs = dep_r.get("geographic_concentration_scale", 3.4)
    ow_tot = rules.get("overall_risk", {}).get("weights") or {}
    ow_perf = float(ow_tot.get("performance", 0.30))
    ow_fin = float(ow_tot.get("financial", 0.25))
    ow_geo = float(ow_tot.get("geopolitical", 0.20))
    ow_dep = float(ow_tot.get("dependency", 0.25))

    perf_raw = rules["performance_score"]["components"]
    perf_components: list = []
    for c in perf_raw:
        row = dict(c)
        # UI expects "formula"; scoring uses SafeEval on "expression" — expose same string
        if row.get("expression") and not row.get("formula"):
            row["formula"] = row["expression"]
        perf_components.append(row)

    return {
        "performance": {
            "overall_weight": ow_perf,
            "data_source": "Internal PO history (same expressions as analytics/scoring.apply_performance_score)",
            "components": perf_components,
            "risk_levels": rules["performance_score"]["risk_levels"],
        },
        "financial": {
            "overall_weight": ow_fin,
            "data_source": "yfinance (live) + Finnhub (live)",
            "weights": fw,
            "risk_levels": proxy["risk_levels"],
            "components": [
                {"id": "debt_risk", "weight": fw.get("debt_risk"), "source": "yfinance", "formula": "D/E × 30"},
                {"id": "liquidity_risk", "weight": fw.get("liquidity_risk"), "source": "yfinance", "formula": "(2.0 - CR) × 60"},
                {"id": "profitability_risk", "weight": fw.get("profitability_risk"), "source": "yfinance", "formula": "(10 - PM%) × 12"},
                {"id": "volatility_risk", "weight": fw.get("volatility_risk"), "source": "yfinance", "formula": "daily_vol × 4000"},
                {"id": "market_trend_risk", "weight": fw.get("market_trend_risk"), "source": "yfinance", "formula": "-annual_return × 200"},
                {"id": "news_sentiment_risk", "weight": fw.get("news_sentiment_risk"), "source": "Finnhub",
                 "formula": "neg×22 + min(14, √articles×1.8) headline+summary keywords"},
            ],
        },
        "geopolitical": {
            "overall_weight": ow_geo,
            "data_source": "Open-Meteo, USGS, GDACS, Google News (all live)",
            "risk_levels": {"LOW": {"min": 0, "max": 12}, "MEDIUM": {"min": 12, "max": 22},
                            "HIGH": {"min": 22, "max": 30}, "CRITICAL": {"min": 30, "max": 100.001}},
            "components": [
                {"id": "weather_severity_risk", "weight": 0.18, "source": "Open-Meteo",
                 "formula": "0.68×forecast_stress + 0.32×latitude_climate_baseline"},
                {"id": "earthquake_risk", "weight": 0.14, "source": "USGS", "formula": "0.55×(Σ(mag-3)×15) capped 100"},
                {"id": "disaster_alert_risk", "weight": 0.28, "source": "GDACS RSS", "formula": "matches × 25"},
                {"id": "news_sentiment_risk", "weight": 0.40, "source": "Google News RSS",
                 "formula": "war/conflict hits×14 + secondary×5 (title+summary)"},
            ],
        },
        "dependency": {
            "overall_weight": ow_dep,
            "data_source": "Internal PO history",
            "components": [
                {"id": "spend_concentration_risk", "weight": dep_w.get("spend_concentration_risk"), "formula": "spend_share% × 12"},
                {"id": "material_single_source_risk", "weight": dep_w.get("material_single_source_risk"),
                 "formula": f"(12 - avg_alternatives) × {ss}"},
                {"id": "geographic_concentration_risk", "weight": dep_w.get("geographic_concentration_risk"),
                 "formula": f"country_share% × {gcs}"},
                {"id": "spend_volatility_risk", "weight": dep_w.get("spend_volatility_risk"), "formula": "CV × 25"},
                {"id": "lead_time_risk", "weight": dep_w.get("lead_time_risk"), "formula": "avg_lead_time × 1.5"},
            ],
            "risk_levels": dep_r["risk_levels"],
        },
        "overall": {
            "data_source": "Weighted composite of operational, financial, geopolitical, and dependency scores (batch run)",
            "components": [
                {
                    "id": k,
                    "label": k.replace("_", " ").title(),
                    "weight": float(v),
                    "formula": f"Weight in composite: {float(v) * 100:.0f}%",
                }
                for k, v in rules["overall_risk"]["weights"].items()
            ],
            "risk_levels": rules["overall_risk"]["risk_levels"],
        },
    }


@app.route("/api/methodology")
def methodology():
    """Return all formulas, weights, levels from config files."""
    return jsonify(_load_methodology_dict())


@app.route("/api/risk", methods=["POST"])
def risk():
    body = request.json or {}
    risk_type = body.get("risk_type", "all")
    supplier_id = body.get("supplier_id")
    country = body.get("country")
    logger.info("API /api/risk ← risk_type=%s supplier=%s country=%s", risk_type, supplier_id, country)

    if risk_type == "financial":
        if not supplier_id:
            return jsonify({"error": "Select a supplier for financial risk"}), 400
        return jsonify(engine.get_financial_risk(supplier_id))

    if risk_type == "geopolitical":
        if not supplier_id and not country:
            return jsonify({"error": "Select a supplier or country for geopolitical risk"}), 400
        return jsonify(engine.get_geopolitical_risk(supplier_id=supplier_id, country=country))

    if risk_type == "performance":
        if not supplier_id:
            return jsonify({"error": "Select a supplier for performance risk"}), 400
        return jsonify(engine.get_performance_risk(supplier_id))

    if risk_type == "dependency":
        if not supplier_id:
            return jsonify({"error": "Select a supplier for dependency risk"}), 400
        return jsonify(engine.get_dependency_risk(supplier_id))

    if risk_type == "all":
        if not supplier_id:
            return jsonify({"error": "Select a supplier"}), 400
        return jsonify(engine.get_all_risks(supplier_id))

    if risk_type == "overall":
        if not supplier_id:
            return jsonify({"error": "Select a supplier for overall risk"}), 400
        return jsonify(engine.get_all_risks(supplier_id))

    return jsonify({"error": f"Unknown risk type: {risk_type}"}), 400


@app.route("/api/filters")
def filters_endpoint():
    return jsonify({
        "suppliers": engine.get_available_suppliers(),
        "countries": engine.get_available_countries(),
        "materials": engine.get_available_materials(),
    })


def _supplier_row_from_overview(supplier_id: str) -> dict | None:
    data = _build_overview()
    sid = str(supplier_id).strip()
    for r in data["suppliers"]:
        if str(r["supplier_id"]).strip() == sid:
            return r
    return None


def _ai_context_from_row(row: dict) -> dict:
    """Bounded AI facts: scores, drivers, alerts, similar cases, deterministic root-cause %."""
    return ai_input.build_ai_input(_HERE, row, correlation_id=get_correlation_id())


def _react_tool_supplier_context(args: dict) -> str:
    sid = str(args.get("supplier_id") or "").strip()
    row = _supplier_row_from_overview(sid)
    if not row:
        return json.dumps({"error": "supplier not found", "supplier_id": sid})
    full = ai_input.build_ai_input(_HERE, row, correlation_id=get_correlation_id())
    return json.dumps(ai_input.curated_facts_for_llm(full), default=str)


def _react_tool_methodology_reference(_args: dict) -> str:
    return json.dumps(_load_methodology_dict(), default=str, separators=(",", ":"))[:80000]


def _react_tool_list_ranked_alternates(args: dict) -> str:
    sid = str(args.get("supplier_id") or "").strip()
    if not sid:
        return json.dumps({"error": "supplier_id is required"})
    lim = min(max(int(args.get("limit") or 15), 1), 40)
    mc = args.get("material_code")
    mc = str(mc).strip() if mc else None
    raw = engine.get_alternate_suppliers(sid, material_code=mc, limit=lim)
    alts = raw.get("alternates") or []
    if not alts:
        return json.dumps(raw, default=str)
    data = _build_overview()
    by_id = {str(r.get("supplier_id")): r for r in data.get("suppliers") or []}
    focal_row = by_id.get(sid)
    preferred = srm_store.preferred_alternate_ids_for_focal(_HERE, sid, limit=80)
    raw["alternates"] = alternate_ranking.rank_alternates(
        _HERE, sid, focal_row, list(alts), by_id, user_preferred_alternate_ids=preferred
    )
    for a in raw["alternates"]:
        codes = a.get("shared_material_codes")
        if isinstance(codes, list) and len(codes) > 12:
            a["shared_material_codes"] = codes[:12] + [f"+{len(codes) - 12} more"]
    return json.dumps(raw, default=str)


def _ai_react_tool_handlers() -> dict:
    return {
        "get_supplier_risk_context": _react_tool_supplier_context,
        "get_methodology_reference": _react_tool_methodology_reference,
        "list_ranked_alternate_suppliers": _react_tool_list_ranked_alternates,
    }


@app.route("/api/store/status")
def store_status():
    p = srm_store.db_path(_HERE)
    return jsonify({"sqlite_path": str(p), "exists": p.exists()})


@app.route("/api/store/snapshots", methods=["GET", "POST"])
def store_snapshots():
    """GET: query stored snapshots. POST: persist current overview as one row per supplier."""
    if request.method == "GET":
        sid = request.args.get("supplier_id")
        src = request.args.get("source")
        after = request.args.get("captured_after")
        before = request.args.get("captured_before")
        lim = min(int(request.args.get("limit", 500) or 500), 5000)
        rows = srm_store.list_snapshots(
            _HERE,
            supplier_id=sid,
            source=src,
            captured_after=after,
            captured_before=before,
            limit=lim,
        )
        return jsonify({"snapshots": rows, "count": len(rows)})

    body = request.json or {}
    ids = body.get("supplier_ids")
    data = _build_overview()
    rows = list(data["suppliers"])
    if ids:
        want = {str(x).strip() for x in ids}
        rows = [r for r in rows if str(r["supplier_id"]).strip() in want]
    source = str(body.get("source") or "manual_api")
    n, cap = srm_store.insert_snapshots_from_rows(
        _HERE,
        rows,
        source=source,
        correlation_id=get_correlation_id(),
    )
    wh = warehouse_mirror.maybe_mirror_snapshots(_HERE, rows, cap, source)
    logger.info("snapshots_post inserted=%s corr=%s", n, get_correlation_id())
    return jsonify({
        "inserted": n,
        "captured_at": cap,
        "overview_generated_at": (data.get("meta") or {}).get("overview_generated_at"),
        "source": source,
        "warehouse_mirror": wh,
    })


@app.route("/api/store/snapshots/trend", methods=["GET"])
def store_snapshots_trend():
    """Portfolio-level aggregates per snapshot batch (distinct captured_at)."""
    lim = min(int(request.args.get("limit_points", 90) or 90), 500)
    points = srm_store.snapshot_portfolio_trend(_HERE, limit_points=lim)
    return jsonify({"points": points, "count": len(points)})


@app.route("/api/store/snapshots/trend/kpis", methods=["GET"])
def store_snapshots_kpi_trend():
    """Sub-KPI averages per batch, extracted from payload_json."""
    group = request.args.get("component_group", "perf_components").strip()
    _KPI_MAP = {
        "perf_components": ["delivery_risk", "quality_risk", "fill_rate_risk", "rejection_risk"],
        "fin_components": ["debt_risk", "liquidity_risk", "profitability_risk", "volatility_risk", "market_trend_risk", "news_sentiment_risk"],
        "geo_components": ["weather_severity_risk", "earthquake_risk", "disaster_alert_risk", "news_sentiment_risk"],
        "dep_components": ["spend_concentration_risk", "material_single_source_risk", "geographic_concentration_risk", "spend_volatility_risk", "lead_time_risk"],
    }
    if group not in _KPI_MAP:
        return jsonify({"error": f"component_group must be one of {list(_KPI_MAP.keys())}"}), 400
    keys = _KPI_MAP[group]
    lim = min(int(request.args.get("limit", 30) or 30), 100)
    points = srm_store.snapshot_kpi_trend(_HERE, component_group=group, kpi_keys=keys, limit_batches=lim)
    return jsonify({"points": points, "count": len(points), "component_group": group, "kpi_keys": keys})


@app.route("/api/store/snapshots/trend/daily", methods=["GET"])
def store_snapshots_trend_daily():
    """Pre-aggregated daily rollups (recomputed when snapshots are written)."""
    lim = min(int(request.args.get("limit_days", 365) or 365), 2000)
    points = srm_store.list_daily_rollups(_HERE, limit=lim)
    return jsonify({"points": points, "count": len(points)})


@app.route("/api/store/snapshots/cohort-trend", methods=["POST"])
def store_snapshots_cohort_trend():
    """
    Snapshot history for a supplier subset (matches current dashboard filters).
    Rank buckets: top critical_n = CRITICAL, next high_n = HIGH, remainder LOW/MEDIUM.
    """
    body = request.json or {}
    raw = body.get("supplier_ids")
    if not isinstance(raw, list):
        return jsonify({"error": "supplier_ids array required", "points": []}), 400
    ids = [str(x).strip() for x in raw if str(x).strip()]
    try:
        critical_n = int(body.get("critical_top_n") or 5)
        high_n = int(body.get("high_next_n") or 5)
        limit_batches = int(body.get("limit_batches") or 8)
    except (TypeError, ValueError):
        return jsonify({"error": "invalid numeric params", "points": []}), 400
    critical_n = max(0, min(critical_n, 50))
    high_n = max(0, min(high_n, 50))
    limit_batches = max(1, min(limit_batches, 120))
    points = srm_store.cohort_snapshot_trend_batches(
        _HERE, ids, critical_n=critical_n, high_n=high_n, limit_batches=limit_batches
    )
    return jsonify({"points": points, "count": len(points)})


@app.route("/api/alerts", methods=["GET"])
def alerts_list():
    status = request.args.get("status")
    lim = min(int(request.args.get("limit", 10000)), 50000)
    raw_sev = (request.args.get("severity") or "").strip()
    sev_list = [x.strip() for x in raw_sev.split(",") if x.strip()] if raw_sev else None
    raw_ex = (request.args.get("exclude_types") or "").strip()
    ex_types = [x.strip() for x in raw_ex.split(",") if x.strip()] if raw_ex else None
    rows = srm_store.list_alerts(
        _HERE, status=status, limit=lim, severities=sev_list, exclude_alert_types=ex_types
    )
    include_pri = request.args.get("include_priority") in ("1", "true", "yes")
    overview_by_id = None
    trend_cache: dict[str, dict] = {}
    if include_pri:
        data = _build_overview()
        overview_by_id = {str(r.get("supplier_id")): r for r in data.get("suppliers") or []}
    enriched = [
        _enrich_alert_list_row(
            _HERE,
            dict(r),
            overview_by_id=overview_by_id,
            trend_cache=trend_cache if include_pri else None,
            include_priority=include_pri,
        )
        for r in rows
    ]
    return jsonify({"alerts": enriched})


@app.route("/api/alerts/<int:alert_id>", methods=["GET", "PATCH"])
def alerts_detail(alert_id: int):
    if request.method == "GET":
        row = srm_store.get_alert(_HERE, alert_id)
        if not row:
            return jsonify({"error": "alert not found"}), 404
        ar = dict(row)
        ar["lifecycle_status"] = _lifecycle_status_from_alert_row(ar)
        return jsonify({"alert": ar})
    body = request.json or {}
    pa: dict = {"actor": body.get("actor"), "correlation_id": get_correlation_id()}
    if "status" in body:
        sr = body.get("status")
        pa["status"] = str(sr).strip().lower() if sr is not None else None
    if "assignee" in body:
        pa["assignee"] = body.get("assignee") or ""
    if "sla_due_at" in body:
        pa["sla_due_at"] = body.get("sla_due_at") or ""
    try:
        ok = srm_store.patch_alert(_HERE, alert_id, **pa)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not ok:
        return jsonify({"error": "alert not found"}), 404
    row = srm_store.get_alert(_HERE, alert_id)
    return jsonify({"ok": True, "alert": row})


@app.route("/api/alerts/<int:alert_id>/audit", methods=["GET"])
def alerts_audit_log(alert_id: int):
    if not srm_store.get_alert(_HERE, alert_id):
        return jsonify({"error": "alert not found"}), 404
    lim = min(int(request.args.get("limit", 100) or 100), 500)
    rows = srm_store.list_alert_audit_log(_HERE, alert_id, limit=lim)
    return jsonify({"entries": rows, "count": len(rows)})


@app.route("/api/alerts/<int:alert_id>/decisions", methods=["GET"])
def alerts_list_decisions(alert_id: int):
    if not srm_store.get_alert(_HERE, alert_id):
        return jsonify({"error": "alert not found"}), 404
    rows = srm_store.list_alert_decisions(_HERE, alert_id)
    return jsonify({"decisions": rows, "count": len(rows)})


@app.route("/api/alerts/auto-scan", methods=["POST"])
def alerts_auto_scan():
    """Create AUTO alerts from current overview using analytics/config/auto_alert_rules.json."""
    body = request.json or {}
    dry_run = bool(body.get("dry_run"))
    data = _build_overview()
    raw_ids = body.get("supplier_ids")
    sid_set: set[str] | None = None
    if isinstance(raw_ids, list) and raw_ids:
        sid_set = {str(x).strip() for x in raw_ids if str(x).strip()}
        if not sid_set:
            sid_set = None
    result = auto_alerts.scan_and_create_alerts(
        _HERE, data["suppliers"], dry_run=dry_run, supplier_ids=sid_set
    )
    return jsonify(result)


@app.route("/api/alerts", methods=["POST"])
def alerts_create():
    body = request.json or {}
    title = (body.get("title") or "").strip()
    if not title:
        return jsonify({"error": "title is required"}), 400
    alert_type = str(body.get("alert_type") or "MANUAL").strip().upper()
    if alert_type not in ("MANUAL", "AUTO"):
        alert_type = "MANUAL"
    sid = body.get("supplier_id")
    sid = str(sid).strip() if sid else None
    out = srm_store.create_alert(
        _HERE,
        supplier_id=sid,
        alert_type=alert_type,
        title=title,
        body=body.get("body"),
        severity=body.get("severity") or "medium",
        risk_context=body.get("risk_context"),
        correlation_id=get_correlation_id(),
    )
    full = srm_store.get_alert(_HERE, int(out["id"]))
    if full:
        events_outbound.emit_alert_created(dict(full), correlation_id=get_correlation_id())
        memo = alert_rag_memo.try_memorize_alert(_HERE, dict(full))
    else:
        memo = {"skipped": True}
    return jsonify({**out, "rag_alert_memo": memo}), 201


@app.route("/api/alerts/<int:alert_id>/decision", methods=["POST"])
def alerts_decision(alert_id: int):
    body = request.json or {}
    decision = (body.get("decision") or "").strip().lower()
    if decision not in ("accepted", "rejected", "deferred"):
        return jsonify({"error": "decision must be accepted | rejected | deferred"}), 400
    alert_before = srm_store.get_alert(_HERE, alert_id)
    if not alert_before:
        return jsonify({"error": "alert not found"}), 404
    dec = srm_store.add_decision(
        _HERE,
        alert_id=alert_id,
        decision=decision,
        action_taken=body.get("action_taken"),
        outcome=body.get("outcome"),
        decided_by=body.get("decided_by"),
        correlation_id=get_correlation_id(),
    )
    alert_row = srm_store.get_alert(_HERE, alert_id) or alert_before
    summary = alert_rag_memo.build_redacted_body(
        alert_row,
        decision=decision,
        action_taken=body.get("action_taken"),
        outcome=body.get("outcome"),
        decided_by=body.get("decided_by"),
        decision_row_id=dec["id"],
        decided_at=dec["decided_at"],
    )
    rag_memo = alert_rag_memo.try_memorize_decision(
        _HERE,
        alert_row,
        decision_row_id=dec["id"],
        decided_at=dec["decided_at"],
        decision=decision,
        action_taken=body.get("action_taken"),
        outcome=body.get("outcome"),
        decided_by=body.get("decided_by"),
    )
    wh = warehouse_mirror.maybe_mirror_alert_decision(
        _HERE,
        alert_id=alert_id,
        decision_id=dec["id"],
        public_id=str(alert_row.get("public_id") or ""),
        decided_at=dec["decided_at"],
        decision=decision,
        supplier_id=str(alert_row.get("supplier_id") or "") or None,
        alert_type=str(alert_row.get("alert_type") or ""),
        summary_text=summary,
    )
    return jsonify({
        "ok": True,
        "alert_id": alert_id,
        "decision": dec,
        "rag_memo": rag_memo,
        "warehouse_mirror": wh,
    })


@app.route("/api/alerts/<int:alert_id>/status", methods=["PATCH"])
def alerts_patch_status(alert_id: int):
    """Legacy path — prefer PATCH /api/alerts/<id> with JSON body."""
    body = request.json or {}
    status = (body.get("status") or "").strip().lower()
    if status not in srm_store.ALLOWED_ALERT_STATUSES:
        return jsonify({
            "error": f"status must be one of: {sorted(srm_store.ALLOWED_ALERT_STATUSES)}",
        }), 400
    try:
        ok = srm_store.patch_alert(
            _HERE,
            alert_id,
            status=status,
            actor=body.get("actor"),
            correlation_id=get_correlation_id(),
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not ok:
        return jsonify({"error": "alert not found"}), 404
    return jsonify({"ok": True})


@app.route("/api/warehouse/status", methods=["GET"])
def warehouse_status():
    """Whether a warehouse mirror URL is configured (does not echo credentials)."""
    u = warehouse_mirror.warehouse_url()
    scheme = u.split(":", 1)[0] if u else None
    return jsonify({"configured": bool(u), "scheme": scheme})


@app.route("/api/chat/analytics", methods=["POST"])
def chat_analytics():
    """
    LangGraph-orchestrated analytical chat.
    Routes: structured metrics | methodology RAG | general LLM.
    Body: { "message": "...", "use_llm_fallback": true }
    """
    body = request.json or {}
    msg = str(body.get("message") or body.get("text") or "").strip()
    use_llm = body.get("use_llm_fallback", True)
    out = langgraph_orchestrator.run_chat(
        msg,
        srm_root=_HERE,
        get_overview=lambda: _build_overview(),
        use_llm_fallback=bool(use_llm),
    )
    if out.get("error") in ("no_matching_query", "message is required"):
        return jsonify(out), 400
    if out.get("query") and out.get("error"):
        return jsonify(out), 400
    return jsonify(out)


@app.route("/api/metrics/query", methods=["POST"])
def metrics_query():
    """
    Allow-listed analytics (no free-form SQL). Body: { "query": "<name>", "params": { ... } }.
    Queries: store_health, portfolio_summary, alert_statistics, snapshot_portfolio_trend,
    snapshot_daily_trend, supplier_snapshot_series, supplier_risk_trend.
    """
    body = request.json or {}
    qname = body.get("query")
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    try:
        out = metrics_api.run_query(str(qname), params, srm_root=_HERE, get_overview=_build_overview)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.exception("metrics query failed")
        return jsonify({"error": str(e)}), 502
    return jsonify({"query": qname, "result": out})


@app.route("/api/ai/status")
def ai_status():
    return jsonify({
        "azure_openai_configured": azure_llm.llm_configured(),
        "deployment": azure_llm.deployment_name(),
        "embeddings_configured": azure_llm.embeddings_configured(),
        "embedding_deployment": azure_llm.embedding_deployment_name(),
        "rag_chunks": rag_store.rag_chunk_count(_HERE),
        "critic_confidence_threshold": azure_llm.critic_confidence_threshold(),
    })


@app.route("/api/ai/intent", methods=["POST"])
def ai_intent_route():
    """Map natural language to suggested API action (rules + optional LLM)."""
    body = request.json or {}
    text = str(body.get("message") or body.get("text") or "").strip()
    if not text:
        return jsonify({"error": "message or text is required"}), 400
    use_llm = body.get("use_llm_fallback", True)
    return jsonify(ai_intent.route_intent(text, use_llm_fallback=bool(use_llm)))


def _rag_ingest_allowed() -> bool:
    key = os.environ.get("SRM_RAG_INGEST_KEY", "").strip()
    if not key:
        return True
    return request.headers.get("X-SRM-RAG-Key", "").strip() == key


@app.route("/api/ai/rag/status", methods=["GET"])
def ai_rag_status():
    return jsonify({
        "chunks": rag_store.rag_chunk_count(_HERE),
        "embeddings_configured": azure_llm.embeddings_configured(),
    })


@app.route("/api/ai/rag/ingest", methods=["POST"])
def ai_rag_ingest():
    """Embed methodology + analytics/knowledge/*.md into SQLite (requires embedding deployment)."""
    if not _rag_ingest_allowed():
        return jsonify({"error": "Set X-SRM-RAG-Key header to match SRM_RAG_INGEST_KEY"}), 403
    if not azure_llm.embeddings_configured():
        return jsonify({
            "error": "Set AZURE_OPENAI_EMBEDDING_DEPLOYMENT (and chat credentials) for RAG ingest.",
        }), 503
    methodology = _load_methodology_dict()
    kd = _HERE / "analytics" / "knowledge"
    triples = rag_ingest.build_all_chunks(methodology, kd if kd.is_dir() else None)
    by_src: dict[str, list[tuple[str, str]]] = {}
    for src, key, body in triples:
        by_src.setdefault(src, []).append((key, body))
    total = 0
    try:
        for src, pairs in by_src.items():
            keys = [p[0] for p in pairs]
            bodies = [p[1] for p in pairs]
            embs = azure_llm.embed_texts(bodies, batch_size=8)
            items = [(keys[i], bodies[i], embs[i]) for i in range(len(keys))]
            rag_store.rag_replace_chunks(_HERE, src, items)
            total += len(items)
    except Exception as e:
        logger.exception("rag ingest failed")
        return jsonify({"error": str(e)}), 502
    return jsonify({"ok": True, "sources": list(by_src.keys()), "chunks": total})


@app.route("/api/ai/methodology_qa", methods=["POST"])
def ai_methodology_qa():
    """Grounded Q&A — optional vector RAG when chunks exist and embeddings are configured."""
    if not azure_llm.llm_configured():
        return jsonify({
            "error": "Azure OpenAI not configured. Set AZURE_OPENAI_API_KEY and AZURE_OPENAI_ENDPOINT (see .env.example).",
        }), 503
    body = request.json or {}
    question = str(body.get("question") or "").strip()
    if not question:
        return jsonify({"error": "question is required"}), 400
    blob = json.dumps(_load_methodology_dict(), default=str, separators=(",", ":"))
    use_rag = body.get("use_rag", True)
    top_k = min(int(body.get("top_k", 8)), 24)
    rag_sources = _rag_sources_for_methodology(body)
    rag_context: str | None = None
    rag_citations: list[dict] = []
    hits: list[dict] = []
    if (
        use_rag
        and azure_llm.embeddings_configured()
        and rag_store.rag_chunk_count(_HERE) > 0
    ):
        try:
            qemb = azure_llm.embed_texts([question], batch_size=1)[0]
            hits = rag_store.rag_search(
                _HERE,
                qemb,
                top_k=top_k,
                sources=rag_sources,
                apply_memory_weighting=_rag_weight_memory(rag_sources),
            )
            if hits:
                rag_context = "\n\n---\n\n".join(
                    f"[{h['source']}:{h['chunk_key']}]\n{h['body']}" for h in hits
                )
                rag_citations = [
                    {
                        "source": h["source"],
                        "chunk_key": h["chunk_key"],
                        "score": round(h["score"], 4),
                        "cosine_similarity": h.get("cosine_similarity"),
                    }
                    for h in hits
                ]
        except Exception:
            logger.exception("RAG retrieve failed; falling back to full methodology blob")
            hits = []
    try:
        if hits:
            rm, rcas = _split_methodology_rag_hits(hits)
            out = azure_llm.methodology_qa_agent(
                question,
                blob,
                rag_methodology_chunks=rm,
                rag_memory_chunks=rcas,
            )
        else:
            out = azure_llm.methodology_qa_agent(question, blob, rag_context=rag_context)
    except Exception as e:
        logger.exception("methodology_qa_agent failed")
        return jsonify({"error": str(e)}), 502
    out["rag_citations"] = rag_citations
    out["rag_sources_used"] = rag_sources or ["*"]
    return jsonify(out)


@app.route("/api/ai/alternate_impact_narratives", methods=["POST"])
def ai_alternate_impact_narratives():
    """Business-strategist one-liners for alternate rows (uses chat deployment, not embeddings)."""
    body = request.json or {}
    focal = str(body.get("focal_supplier_id") or "").strip()
    raw_rows = body.get("rows")
    if not focal or not isinstance(raw_rows, list):
        return jsonify({"error": "focal_supplier_id and rows[] required", "narratives": {}}), 400
    rows: list[dict[str, Any]] = []
    for x in raw_rows[:15]:
        if not isinstance(x, dict):
            continue
        sid = str(x.get("supplier_id") or "").strip()
        if not sid:
            continue
        rows.append(
            {
                "supplier_id": sid,
                "focal_overall": x.get("focal_overall"),
                "alt_batch_overall": x.get("alt_batch_overall"),
                "alt_live_overall": x.get("alt_live_overall"),
                "shared_material_count": x.get("shared_material_count"),
            }
        )
    out = azure_llm.alternate_business_impact_narratives(focal, rows)
    if out.get("error"):
        return jsonify(out), 503
    return jsonify(out)


@app.route("/api/ai/synthesize/alternates", methods=["POST"])
def ai_synthesize_alternates():
    """
    Response synthesizer: rich narrative for alternate suppliers.
    Body: { "focal_supplier_id": "V110", "alternates": [...] }
    Uses LangGraph synthesizer agent with LLM fallback.
    """
    body = request.json or {}
    focal = str(body.get("focal_supplier_id") or "").strip()
    if not focal:
        return jsonify({"error": "focal_supplier_id required"}), 400

    data = _build_overview()
    by_id = {str(r.get("supplier_id")): r for r in data.get("suppliers") or []}
    focal_data = by_id.get(focal) or {}

    raw_alts = body.get("alternates") or []
    if not raw_alts:
        return jsonify({"error": "alternates[] required"}), 400

    for a in raw_alts:
        sid = str(a.get("supplier_id") or "")
        if sid and sid in by_id:
            ov = by_id[sid]
            a["batch_overall_risk_score"] = ov.get("overall_risk_score")
            a["financial_risk_score"] = ov.get("financial_risk_score")
            a["geopolitical_risk_score"] = ov.get("geopolitical_risk_score")
            a["country"] = a.get("country") or ov.get("country")
            a["supplier_name"] = a.get("supplier_name") or ov.get("supplier_name")

    focal_alerts_raw = body.get("focal_alerts")
    focal_alerts: list[dict[str, Any]] = []
    if isinstance(focal_alerts_raw, list):
        for x in focal_alerts_raw[:8]:
            if not isinstance(x, dict):
                continue
            focal_alerts.append({
                "title": str(x.get("title") or "")[:240],
                "severity": str(x.get("severity") or "")[:32],
                "alert_type": str(x.get("alert_type") or "")[:32],
                "body": str(x.get("body") or "")[:400],
            })

    result = langgraph_orchestrator.synthesize_alternate_narrative(
        focal, focal_data, raw_alts, focal_alerts=focal_alerts or None,
    )
    return jsonify(result)


@app.route("/api/ai/synthesize/alert", methods=["POST"])
def ai_synthesize_alert():
    """
    Generate a human-readable narrative for an alert's risk context.
    Body: { "risk_context": {...}, "supplier_id": "V110", "supplier_name": "..." }
    """
    body = request.json or {}
    ctx = body.get("risk_context") or {}
    sid = str(body.get("supplier_id") or ctx.get("supplier_id") or "").strip()
    sname = str(body.get("supplier_name") or sid)

    if not ctx:
        return jsonify({"narrative": "No risk context available for this alert."})

    variables = ctx.get("variables") or ctx.get("scores_at_alert") or {}
    levels = ctx.get("risk_levels") or {}
    driver = ctx.get("primary_risk_driver") or ""
    breakdown = ctx.get("pillar_breakdown") or {}
    trend_dir = ctx.get("trend_direction") or "unknown"
    trend_change = ctx.get("trend_risk_change")
    rule_id = ctx.get("rule_id") or ""
    expr = ctx.get("condition_expr") or ""
    summary = ctx.get("summary") or ""

    live_overview = body.get("live_overview")
    if not isinstance(live_overview, dict):
        live_overview = {}

    if not azure_llm.llm_configured():
        narrative = _build_deterministic_alert_narrative(
            sid, sname, variables, levels, driver, breakdown,
            trend_dir, trend_change, rule_id, expr, live_overview=live_overview,
        )
        return jsonify({"narrative": narrative, "source": "deterministic"})

    live_blob = ""
    if live_overview:
        live_blob = f"\n- Current live portfolio snapshot (latest refresh): {json.dumps(live_overview, default=str)[:3500]}"

    prompt = f"""You are a Senior Strategic Risk Analyst advising an executive procurement committee.
Write a clear explanation of why supplier {sid} ({sname}) is in critical alert state. Use plain language.

Context:
- Rule triggered: {rule_id} (condition: {expr})
- Overall risk score (from alert snapshot): {variables.get('overall', 'N/A')}/100
- Primary risk driver: {driver}
- Pillar scores: Performance={variables.get('performance', 'N/A')}, Financial={variables.get('financial', 'N/A')}, Geopolitical={variables.get('geo', 'N/A')}, Dependency={variables.get('dependency', 'N/A')}
- Risk levels: {json.dumps(levels)}
- Trend: {trend_dir} (change: {trend_change if trend_change is not None else 'no data'})
- Alert summary field: {summary[:500] if summary else 'N/A'}{live_blob}

Write 4-5 short paragraphs:
1. WHY this alert fired — threshold / rule breach in simple terms
2. What the primary driver means for supply continuity
3. Pillar interpretation vs bands (LOW/MEDIUM/HIGH/CRITICAL as applicable)
4. Potential loss / exposure if the situation is NOT addressed (use spend share % only as qualitative exposure if provided — no dollar claims without data)
5. Concrete next steps for procurement

No JSON, no code."""

    try:
        system_msg = (
            "You are a Senior Strategic Risk Analyst. Be precise, non-alarmist, and actionable. "
            "Do not invent financial figures; use only numbers from the context."
        )
        narrative = azure_llm.chat_completion(system_msg, prompt, temperature=0.3)
        if not narrative.strip():
            raise ValueError("Empty LLM response")
        return jsonify({"narrative": narrative.strip(), "source": "llm"})
    except Exception:
        logger.exception("LLM alert narrative failed, using deterministic fallback")
        narrative = _build_deterministic_alert_narrative(
            sid, sname, variables, levels, driver, breakdown,
            trend_dir, trend_change, rule_id, expr, live_overview=live_overview,
        )
        return jsonify({"narrative": narrative, "source": "deterministic"})


def _build_deterministic_alert_narrative(
    sid: str, sname: str, variables: dict, levels: dict,
    driver: str, breakdown: dict, trend_dir: str,
    trend_change, rule_id: str, expr: str,
    *,
    live_overview: dict | None = None,
) -> str:
    overall = variables.get("overall")
    parts = []

    parts.append(
        f"This alert was triggered because {sname} ({sid}) has an overall risk score of "
        f"{overall:.1f} out of 100, which exceeds the critical threshold"
        f"{' of ' + expr.split('>=')[-1].strip() if '>=' in expr else ''}. "
        f"The system automatically flags suppliers whose composite risk score crosses into the CRITICAL band."
        if overall is not None else
        f"This alert was triggered because {sname} ({sid}) breached a critical risk threshold."
    )

    if driver:
        driver_score = variables.get(driver.lower(), variables.get("dependency"))
        explanation = {
            "Dependency": "This means the organization has high supply concentration risk with this vendor — "
                          "they may be a sole source for critical materials, have volatile spend patterns, "
                          "or long lead times that make switching difficult.",
            "Financial": "This indicates the vendor shows signs of financial stress — "
                         "high debt levels, weak liquidity, or declining profitability that could "
                         "affect their ability to fulfill orders reliably.",
            "Performance": "This means the vendor has operational issues — late deliveries, quality "
                           "deviations, low fill rates, or high rejection rates on purchase orders.",
            "Geopolitical": "This reflects elevated country-level risks — war / conflict headlines, "
                            "natural disaster exposure, earthquake zones, or severe weather patterns "
                            "affecting the supplier's operating region.",
        }.get(driver, f"The {driver} pillar is the strongest contributor to the overall risk score.")

        parts.append(
            f"The primary risk driver is {driver}"
            f"{f' at {driver_score:.1f}/100' if driver_score is not None else ''}. "
            f"{explanation}"
        )

    score_items = []
    for label, key in [("Performance", "performance"), ("Financial", "financial"),
                       ("Geopolitical", "geo"), ("Dependency", "dependency")]:
        s = variables.get(key)
        lv = levels.get(label.lower(), levels.get(key, ""))
        if s is not None:
            band = lv.upper() if lv else ("CRITICAL" if s >= 34 else "HIGH" if s >= 31.25 else "MEDIUM" if s >= 22 else "LOW")
            score_items.append(f"{label}: {s:.1f} ({band})")
    if score_items:
        parts.append(f"Pillar breakdown — {', '.join(score_items)}.")

    if trend_dir and trend_dir != "unknown":
        trend_text = f"The risk trend is currently {trend_dir}"
        if trend_change is not None and trend_change != 0:
            trend_text += f" with a change of {trend_change:+.1f} points since the last snapshot"
        trend_text += "."
        parts.append(trend_text)

    if live_overview:
        lo_parts = []
        for k, lab in [
            ("overall_risk_score", "Live overall"),
            ("financial_risk_score", "Live financial"),
            ("geopolitical_risk_score", "Live geopolitical"),
            ("dependency_risk_score", "Dependency"),
            ("performance_risk_score", "Performance"),
            ("spend_share_pct", "Spend share %"),
        ]:
            v = live_overview.get(k)
            if v is not None and str(v).strip() != "":
                try:
                    lo_parts.append(f"{lab}: {float(v):.2f}" if isinstance(v, (int, float)) else f"{lab}: {v}")
                except (TypeError, ValueError):
                    lo_parts.append(f"{lab}: {v}")
        if lo_parts:
            parts.append(
                "Latest portfolio refresh (live where applicable): " + "; ".join(lo_parts) + "."
            )

    spend = None
    if live_overview:
        try:
            s = live_overview.get("spend_share_pct")
            spend = float(s) if s is not None and str(s).strip() != "" else None
        except (TypeError, ValueError):
            spend = None
    if spend is not None:
        parts.append(
            f"If unaddressed, roughly {spend:.1f}% of spend share in the current filtered view is exposed to this "
            f"supplier's failure mode — translating to potential line stoppage or expedite costs until alternates are qualified."
        )
    else:
        parts.append(
            "If unaddressed, typical impacts include production delays, expedited freight, and revenue-at-risk until "
            "alternate sourcing is qualified or the focal supplier recovers."
        )

    parts.append(
        f"Recommended action: Review alternate suppliers for {sid} and consider "
        f"dual-sourcing strategies to reduce exposure. Prioritize reviewing the "
        f"{driver.lower()} risk factors and engage the supplier on mitigation plans."
        if driver else
        f"Recommended action: Review this supplier's risk profile and consider mitigation strategies."
    )

    return "\n\n".join(parts)


@app.route("/api/ai/synthesize/risk", methods=["POST"])
def ai_synthesize_risk():
    """
    Response synthesizer: rich narrative for a risk pillar.
    Body: { "pillar": "operational", "stats": { ... } }
    """
    body = request.json or {}
    pillar = str(body.get("pillar") or "").strip()
    if not pillar:
        return jsonify({"error": "pillar required"}), 400

    stats = body.get("stats")
    if not stats:
        data = _build_overview()
        rows = data.get("suppliers") or []
        score_key = {
            "operational": "performance_risk_score",
            "financial": "financial_risk_score",
            "geopolitical": "geopolitical_risk_score",
            "dependency": "dependency_risk_score",
        }.get(pillar, "overall_risk_score")
        level_key = score_key.replace("_score", "_level")

        scores = []
        levels: dict[str, int] = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
        top_risky: list[dict] = []
        for r in rows:
            s = r.get(score_key)
            if s is not None:
                try:
                    fv = float(s)
                    import math as _math
                    if not _math.isnan(fv):
                        scores.append(fv)
                        top_risky.append({"supplier_id": r.get("supplier_id"), "score": fv})
                except (TypeError, ValueError):
                    pass
            lv = str(r.get(level_key) or "").upper()
            if lv in levels:
                levels[lv] += 1

        top_risky.sort(key=lambda x: -x["score"])
        stats = {
            "supplier_count": len(rows),
            "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
            "levels": levels,
            "top_5_riskiest": top_risky[:5],
        }

    result = langgraph_orchestrator.synthesize_risk_narrative(pillar, stats)
    return jsonify(result)


@app.route("/api/ai/methodology_qa/stream", methods=["POST"])
def ai_methodology_qa_stream():
    """SSE stream of plain-text methodology answer (same RAG context as non-stream when enabled)."""
    if not azure_llm.llm_configured():
        return jsonify({"error": "Azure OpenAI not configured"}), 503
    body = request.json or {}
    question = str(body.get("question") or "").strip()
    if not question:
        return jsonify({"error": "question is required"}), 400
    blob = json.dumps(_load_methodology_dict(), default=str, separators=(",", ":"))
    use_rag = body.get("use_rag", True)
    top_k = min(int(body.get("top_k", 8)), 24)
    rag_sources = _rag_sources_for_methodology(body)
    ref_text = blob[:45000]
    stream_hits: list[dict] = []
    if (
        use_rag
        and azure_llm.embeddings_configured()
        and rag_store.rag_chunk_count(_HERE) > 0
    ):
        try:
            qemb = azure_llm.embed_texts([question], batch_size=1)[0]
            stream_hits = rag_store.rag_search(
                _HERE,
                qemb,
                top_k=top_k,
                sources=rag_sources,
                apply_memory_weighting=_rag_weight_memory(rag_sources),
            )
            if stream_hits:
                rm, rcas = _split_methodology_rag_hits(stream_hits)
                parts = []
                if rm:
                    parts.append("[Methodology Context]\n" + rm)
                if rcas:
                    parts.append("[Similar Cases]\n" + rcas)
                ref_text = "\n\n".join(parts)[:45000] if parts else blob[:45000]
        except Exception:
            logger.exception("RAG retrieve failed for stream")

    def gen():
        try:
            for frag in azure_llm.methodology_qa_answer_stream(question, ref_text):
                yield f"data: {json.dumps({'t': frag})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        yield "data: [DONE]\n\n"

    return Response(
        stream_with_context(gen()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.route("/api/ai/portfolio_summary", methods=["POST"])
def ai_portfolio_summary():
    """
    One LLM call over bounded portfolio aggregates (not N× per-supplier).
    Body: supplier_ids optional, max_suppliers (default 40, max 80).
    """
    if not azure_llm.llm_configured():
        return jsonify({"error": "Azure OpenAI not configured"}), 503
    body = request.json or {}
    try:
        facts = _portfolio_facts_for_llm(body)
        out = azure_llm.portfolio_summary_agent(facts)
    except Exception as e:
        logger.exception("portfolio_summary_agent failed")
        return jsonify({"error": str(e)}), 502
    return jsonify({"facts": facts, "summary": out, "correlation_id": get_correlation_id()})


@app.route("/api/ai/runs", methods=["GET"])
def ai_runs_list():
    sid = request.args.get("supplier_id")
    lim = min(int(request.args.get("limit", 20)), 100)
    rows = srm_store.list_ai_runs(_HERE, supplier_id=sid, limit=lim)
    return jsonify({"runs": rows})


@app.route("/api/ai/runs/<int:run_id>", methods=["GET"])
def ai_run_get(run_id: int):
    """Single stored run. Query include_input=true returns curated_input (exact LLM-facing facts)."""
    row = srm_store.get_ai_run(_HERE, run_id)
    if not row:
        return jsonify({"error": "run not found"}), 404
    include_input = request.args.get("include_input") in ("1", "true", "yes")
    out = dict(row)
    for key in ("context_json", "recommendation_json", "critic_json", "drivers_json"):
        raw = out.get(key)
        if isinstance(raw, str) and raw.strip():
            try:
                out[key] = json.loads(raw)
            except json.JSONDecodeError:
                pass
    if not include_input:
        out.pop("context_json", None)
    else:
        ctx = out.get("context_json")
        if isinstance(ctx, dict):
            ci = ctx.get("curated_input")
            if ci is None:
                ci = ai_input.curated_facts_for_llm(ctx)
            out["curated_input"] = ci
    return jsonify({"run": out, "correlation_id": get_correlation_id()})


@app.route("/api/ai/analyze", methods=["POST"])
def ai_analyze():
    """
    Bounded AI input → recommendation LLM → optional critic LLM → stored in SQLite.
    Body: { "supplier_id": "V001", "include_critic": true, "mode": "standard" | "react",
            "clarification_answers": { ... } (optional, merged into context for re-run),
            "enhance_driver_summary_llm": true|false (optional; default from SRM_AI_DRIVER_SUMMARY) }
    """
    body = request.json or {}
    supplier_id = body.get("supplier_id")
    if not supplier_id:
        return jsonify({"error": "supplier_id is required"}), 400
    if not azure_llm.llm_configured():
        return jsonify({
            "error": "Azure OpenAI not configured. Set AZURE_OPENAI_API_KEY and AZURE_OPENAI_ENDPOINT (see .env.example).",
        }), 503

    row = _supplier_row_from_overview(str(supplier_id).strip())
    if not row:
        return jsonify({"error": f"Supplier {supplier_id} not found in overview"}), 404

    mode = str(body.get("mode") or "standard").strip().lower()
    if mode not in ("standard", "react"):
        return jsonify({"error": 'mode must be "standard" or "react"'}), 400

    clar = body.get("clarification_answers") or body.get("user_clarifications")
    if not isinstance(clar, dict):
        clar = None
    ed = body.get("enhance_driver_summary_llm")
    enhance = ed if isinstance(ed, bool) else None
    ctx = ai_input.build_ai_input(
        _HERE,
        row,
        correlation_id=get_correlation_id(),
        enhance_drivers_llm=enhance,
        user_clarifications=clar,
    )
    curated = ai_input.curated_facts_for_llm(ctx)
    ctx_for_store = {**ctx, "analysis_mode": mode, "curated_input": curated}
    try:
        if mode == "react":
            recommendation = azure_llm.recommendation_agent_react(
                str(row.get("supplier_id")),
                _ai_react_tool_handlers(),
            )
        else:
            recommendation = azure_llm.recommendation_agent(curated)
    except Exception as e:
        logger.exception("recommendation_agent failed (%s)", mode)
        return jsonify({"error": str(e)}), 502

    include_critic = body.get("include_critic", True)
    critic: dict | None = None
    if include_critic:
        try:
            critic = azure_llm.critic_agent(recommendation, curated)
        except Exception as e:
            logger.exception("critic_agent failed")
            return jsonify({"error": f"Critic failed: {e}", "recommendation": recommendation}), 502

    conf = float(critic["confidence_score"]) if critic else None
    verdict = critic.get("verdict") if critic else None
    meta = srm_store.insert_ai_run(
        _HERE,
        supplier_id=str(row.get("supplier_id")),
        context=ctx_for_store,
        recommendation=recommendation,
        critic=critic,
        confidence=conf,
        verdict=verdict,
        correlation_id=get_correlation_id(),
        drivers_json=list(ctx.get("drivers") or []),
        ai_driver_summary=ctx.get("ai_driver_summary"),
    )
    logger.info(
        "ai_analyze completed supplier=%s mode=%s run_id=%s corr=%s",
        row.get("supplier_id"),
        mode,
        meta.get("id"),
        get_correlation_id(),
    )

    human_review = True
    requires_user_input = False
    if critic:
        thresh = azure_llm.critic_confidence_threshold()
        human_review = critic.get("verdict") == "REVIEW" or conf is not None and conf < thresh
        requires_user_input = bool(critic.get("requires_user_input")) or (
            conf is not None and conf < thresh
        )

    ai_status = (critic or {}).get("ai_status")
    return jsonify({
        "supplier_id": row.get("supplier_id"),
        "context": ctx,
        "curated_input": curated,
        "mode": mode,
        "recommendation": recommendation,
        "critic": critic,
        "human_review_required": human_review,
        "requires_user_input": requires_user_input,
        "ai_status": ai_status,
        "run": meta,
    })


@app.route("/api/chat/mail", methods=["POST"])
def chat_mail_report():
    """
    Send the chat conversation as an email report.
    Body: { "to": "email", "subject": "...", "body": "..." }
    """
    body_j = request.json or {}
    to_addr = str(body_j.get("to") or os.environ.get("SRM_MAIL_TO", "")).strip()
    subject = str(body_j.get("subject") or "[SRM] Chat Report").strip()
    mail_body = str(body_j.get("body") or "").strip()
    if not to_addr:
        return jsonify({"error": "Recipient email is required (set SRM_MAIL_TO in .env or pass 'to')"}), 400
    if not mail_body:
        return jsonify({"error": "body is required"}), 400

    from email.mime.multipart import MIMEMultipart as _MMP
    from email.mime.text import MIMEText as _MT
    import smtplib as _smtp

    host = os.environ.get("SRM_SMTP_HOST", "").strip()
    if not host:
        return jsonify({"error": "SMTP not configured. Set SRM_SMTP_HOST in .env."}), 503
    port = int(os.environ.get("SRM_SMTP_PORT", "587") or 587)
    user = os.environ.get("SRM_SMTP_USER", "").strip()
    password = os.environ.get("SRM_SMTP_PASSWORD", "").strip()
    from_addr = os.environ.get("SRM_MAIL_FROM", user).strip()

    msg = _MMP()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg.attach(_MT(mail_body, "plain", "utf-8"))
    try:
        with _smtp.SMTP(host, port, timeout=30) as s:
            if os.environ.get("SRM_SMTP_STARTTLS", "1").strip().lower() in ("1", "true", "yes"):
                s.starttls()
            if user and password:
                s.login(user, password)
            s.sendmail(from_addr, [to_addr], msg.as_string())
        return jsonify({"ok": True, "to": to_addr})
    except Exception as e:
        logger.exception("Chat mail send failed")
        err = str(e)
        hint = ""
        if "530" in err or "Authentication Required" in err or "535" in err:
            hint = (
                " Gmail requires an App Password (not your normal password): enable 2-Step Verification, "
                "then create an App Password and set SRM_SMTP_PASSWORD in .env. "
                "See https://support.google.com/accounts/answer/185833"
            )
        return jsonify({"error": f"Mail send failed: {e}", "hint": hint.strip() or None}), 502


def _scheduled_snapshots() -> None:
    try:
        data = _build_overview()
        n, cap = srm_store.insert_snapshots_from_rows(
            _HERE, data["suppliers"], source="scheduled", correlation_id=None
        )
        warehouse_mirror.maybe_mirror_snapshots(_HERE, data["suppliers"], cap, "scheduled")
        logger.info("Scheduled snapshot: inserted %s rows at %s", n, cap)
    except Exception:
        logger.exception("Scheduled snapshot failed")


def _scheduled_autoscan() -> None:
    try:
        data = _build_overview()
        r = auto_alerts.scan_and_create_alerts(_HERE, data["suppliers"], dry_run=False)
        if not r.get("skipped"):
            logger.info("Scheduled auto-scan: created %s", len(r.get("created") or []))
    except Exception:
        logger.exception("Scheduled auto-scan failed")


_snap_min = int(os.environ.get("SRM_SNAPSHOT_INTERVAL_MINUTES", "0") or 0)
_scan_min = int(os.environ.get("SRM_AUTOSCAN_INTERVAL_MINUTES", "0") or 0)
srm_scheduler.start_srm_scheduler(_scheduled_snapshots, _snap_min, _scheduled_autoscan, _scan_min)


if __name__ == "__main__":
    _build_overview()
    _port = int(os.environ.get("SRM_API_PORT", "5055"))
    print("\n  Supply Risk Management API")
    print(f"  http://localhost:{_port}\n")
    app.run(host="0.0.0.0", port=_port, debug=False)
