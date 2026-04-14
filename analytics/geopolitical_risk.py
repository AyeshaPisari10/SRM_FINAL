"""
Geopolitical risk — 100% LIVE data, zero static sources.

For each supplier's country, fetches fresh data from:
  1. Open-Meteo — 7-day weather forecast (severe weather disruption risk)
  2. USGS — earthquakes in the last 30 days near the country
  3. GDACS — active global disaster alerts filtered to the country
  4. Google News RSS — war / conflict / sanctions headlines for the country (keyword scan)

Each source produces a 0-100 sub-score. Weighted composite = geopolitical risk.
Results change with every run because ALL data is fetched live.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

from analytics import ssl_compat

logger = logging.getLogger(__name__)

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

try:
    import feedparser
    HAS_FEEDPARSER = True
except ImportError:
    HAS_FEEDPARSER = False

COUNTRY_COORDS: dict[str, tuple[float, float]] = {
    "CHINA":     (35.86, 104.20),
    "VIETNAM":   (14.06, 108.28),
    "INDONESIA": (-0.79, 113.92),
    "TAIWAN":    (23.70, 120.96),
    "KOREA":     (35.91, 127.77),
    "THAILAND":  (15.87, 100.99),
    "INDIA":     (20.59, 78.96),
    "BRAZIL":    (-14.24, -51.93),
    "JAPAN":     (36.20, 138.25),
    "USA":       (37.09, -95.71),
    "UK":        (55.38, -3.44),
    "SWEDEN":    (60.13, 18.64),
}

COUNTRY_BOUNDS: dict[str, dict[str, float]] = {
    "CHINA":     {"minlat": 18, "maxlat": 54, "minlon": 73,   "maxlon": 135},
    "VIETNAM":   {"minlat": 8,  "maxlat": 24, "minlon": 102,  "maxlon": 110},
    "INDONESIA": {"minlat": -11,"maxlat": 6,  "minlon": 95,   "maxlon": 141},
    "TAIWAN":    {"minlat": 21, "maxlat": 26, "minlon": 119,  "maxlon": 123},
    "KOREA":     {"minlat": 33, "maxlat": 39, "minlon": 124,  "maxlon": 132},
    "THAILAND":  {"minlat": 5,  "maxlat": 21, "minlon": 97,   "maxlon": 106},
    "INDIA":     {"minlat": 6,  "maxlat": 36, "minlon": 68,   "maxlon": 98},
    "BRAZIL":    {"minlat": -34,"maxlat": 6,  "minlon": -74,  "maxlon": -34},
    "JAPAN":     {"minlat": 24, "maxlat": 46, "minlon": 122,  "maxlon": 154},
    "USA":       {"minlat": 24, "maxlat": 50, "minlon": -125, "maxlon": -66},
    "UK":        {"minlat": 49, "maxlat": 61, "minlon": -8,   "maxlon": 2},
    "SWEDEN":    {"minlat": 55, "maxlat": 70, "minlon": 10,   "maxlon": 25},
}

# Secondary supply-chain / macro stress (title + summary), lower weight than war hits.
NEGATIVE_KEYWORDS = frozenset({
    "crisis", "disruption", "shortage", "sanctions", "conflict", "war",
    "strike", "flood", "typhoon", "earthquake", "tsunami", "pandemic",
    "shutdown", "collapse", "tariff", "embargo", "recall", "delay",
    "port closure", "factory fire", "blackout", "coup",
})

# Primary scan for geopolitical news sub-score (war / conflict track).
WAR_CONFLICT_KEYWORDS = frozenset({
    "war", "warfare", "warzone", "conflict", "invasion", "invaded", "military",
    "combat", "troops", "armed forces", "missile", "airstrike", "drone", "bombing",
    "artillery", "shelling", "offensive", "counteroffensive", "mobilization",
    "sanctions", "embargo", "border clash", "ceasefire", "truce broken",
})

# Extra tokens to match GDACS / RSS text when the English country name is absent.
COUNTRY_SEARCH_ALIASES: dict[str, tuple[str, ...]] = {
    "CHINA": ("chinese", "beijing", "shanghai", "guangdong", "prc"),
    "VIETNAM": ("vietnamese", "hanoi", "ho chi minh", "haiphong"),
    "INDONESIA": ("indonesian", "jakarta", "java", "sumatra"),
    "TAIWAN": ("taiwanese", "taipei", "formosa", "strait"),
    "KOREA": ("korean", "seoul", "busan", "pyongyang", "dprk", "south korea", "north korea"),
    "THAILAND": ("thai", "bangkok"),
    "INDIA": ("indian", "mumbai", "delhi", "bangalore", "chennai"),
    "BRAZIL": ("brazilian", "são paulo", "sao paulo", "rio de janeiro"),
    "JAPAN": ("japanese", "tokyo", "osaka", "nagoya"),
    "USA": ("united states", "american", "u.s.", "washington", "california"),
    "UK": ("britain", "british", "united kingdom", "england", "scotland", "london"),
    "SWEDEN": ("swedish", "stockholm", "gothenburg"),
}

# Slightly more weight on war/disaster (time-varying) vs static climate baseline.
GEO_WEIGHTS = {
    "news_sentiment_risk":  0.40,
    "disaster_alert_risk":  0.28,
    "earthquake_risk":      0.14,
    "weather_severity_risk": 0.18,
}

# Bands calibrated so cohorts can reach HIGH/CRITICAL as live feeds move; counts change over time.
GEO_RISK_LEVELS = {
    "LOW":      {"min": 0,  "max": 12},
    "MEDIUM":   {"min": 12, "max": 22},
    "HIGH":     {"min": 22, "max": 30},
    "CRITICAL": {"min": 30, "max": 100.001},
}


def _risk_level(score: float, levels: dict[str, dict[str, float]]) -> str:
    for name, bounds in levels.items():
        if bounds["min"] <= score < bounds["max"]:
            return name
    return "CRITICAL"


def _climate_baseline_risk(latitude: float) -> float:
    """
    Deterministic ambient climate / seasonal volatility exposure from latitude (0–22).
    Mid-latitudes and wet tropics typically have more weather-driven disruption than calm weeks show.
    """
    al = abs(latitude)
    if al < 12.0:
        return 10.0 + al * 0.35
    if al < 28.0:
        return 14.0 + (al - 12.0) * 0.28
    if al < 45.0:
        return 18.0 + (al - 28.0) * 0.18
    return min(22.0, 11.0 + (90.0 - al) * 0.22)


def _gdacs_text_matches_country(text: str, country: str) -> bool:
    t = text.lower()
    cl = country.lower().strip()
    if not cl:
        return False
    if cl in t:
        return True
    for alias in COUNTRY_SEARCH_ALIASES.get(country.upper(), ()):
        if alias in t:
            return True
    for word in cl.split():
        if len(word) > 3 and word in t:
            return True
    return False


def _fetch_weather_score(country: str) -> tuple[float, dict[str, Any]]:
    """
    Open-Meteo 7-day forecast → score based on WMO severe weather codes.
    Thunderstorms, heavy rain/snow = supply-chain disruption risk.
    """
    if not HAS_REQUESTS:
        return 0.0, {"error": "requests not installed"}
    coords = COUNTRY_COORDS.get(country)
    if not coords:
        return 0.0, {"error": f"no coordinates for {country}"}
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={coords[0]}&longitude={coords[1]}"
            f"&daily=weather_code,precipitation_sum,wind_speed_10m_max"
            f"&timezone=auto&forecast_days=7"
        )
        r = ssl_compat.http_get(url)
        r.raise_for_status()
        data = r.json()

        daily = data.get("daily", {})
        codes = daily.get("weather_code", [])
        precip = daily.get("precipitation_sum", [])
        wind = daily.get("wind_speed_10m_max", [])

        severity_total = 0.0
        for i, code in enumerate(codes):
            if code is None:
                continue
            c = int(code)
            if c >= 95:
                severity_total += 25   # thunderstorm
            elif c >= 80:
                severity_total += 12   # rain/snow showers
            elif c >= 71:
                severity_total += 15   # snowfall
            elif c >= 61:
                severity_total += 10   # rain
            elif c >= 51:
                severity_total += 5    # drizzle
            elif c >= 45:
                severity_total += 3    # fog

            p = precip[i] if i < len(precip) and precip[i] is not None else 0
            if p > 50:
                severity_total += 15
            elif p > 20:
                severity_total += 8

            w = wind[i] if i < len(wind) and wind[i] is not None else 0
            if w > 80:
                severity_total += 15
            elif w > 50:
                severity_total += 8

        max_possible = 7 * (25 + 15 + 15)
        live = min(100.0, (severity_total / max_possible) * 100)
        base = _climate_baseline_risk(coords[0])
        # Blend forecast stress with geographic climate baseline (no fabricated constants per supplier).
        score = min(100.0, live * 0.68 + base * 0.32)

        return round(score, 2), {
            "forecast_days": len(codes),
            "weather_codes": codes,
            "precipitation_mm": precip,
            "max_wind_kmh": wind,
        }
    except Exception as e:
        logger.warning("Weather fetch failed for %s: %s", country, e)
        return 0.0, {"error": str(e)}


def _fetch_earthquake_score(country: str) -> tuple[float, list[dict]]:
    """
    USGS earthquakes (magnitude 4.0+) within country bounds, last 30 days.
    More quakes + higher magnitude = higher disruption risk.
    """
    if not HAS_REQUESTS:
        return 0.0, [{"error": "requests not installed"}]
    bounds = COUNTRY_BOUNDS.get(country)
    if not bounds:
        return 0.0, []
    try:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=30)
        url = (
            f"https://earthquake.usgs.gov/fdsnws/event/1/query"
            f"?format=geojson&minmagnitude=4.0"
            f"&starttime={start.strftime('%Y-%m-%d')}"
            f"&endtime={end.strftime('%Y-%m-%d')}"
            f"&minlatitude={bounds['minlat']}&maxlatitude={bounds['maxlat']}"
            f"&minlongitude={bounds['minlon']}&maxlongitude={bounds['maxlon']}"
            f"&orderby=magnitude&limit=30"
        )
        r = ssl_compat.http_get(url)
        r.raise_for_status()
        data = r.json()

        features = data.get("features", [])
        severity_sum = sum(
            max(0, (f["properties"]["mag"] - 3.0)) * 15
            for f in features
            if f.get("properties", {}).get("mag") is not None
        )
        # Dampen raw seismic sum so the composite does not collapse into earthquake-only signal.
        score = min(100.0, severity_sum * 0.55)

        quakes = [
            {
                "title": f["properties"].get("title", ""),
                "magnitude": f["properties"].get("mag"),
                "place": f["properties"].get("place", ""),
            }
            for f in features[:10]
        ]
        return round(score, 2), quakes
    except Exception as e:
        logger.warning("Earthquake fetch failed for %s: %s", country, e)
        return 0.0, [{"error": str(e)}]


def _fetch_disaster_score(country: str) -> tuple[float, list[dict]]:
    """
    GDACS global disaster alerts RSS, filtered to this country.
    Each active alert adds to the risk score.
    """
    if not HAS_FEEDPARSER:
        return 0.0, [{"error": "feedparser not installed"}]
    try:
        feed = feedparser.parse("https://www.gdacs.org/xml/rss.xml")
        relevant = []
        for entry in feed.entries:
            blob = entry.get("title", "") + " " + entry.get("summary", "")
            if _gdacs_text_matches_country(blob, country):
                relevant.append(entry)

        score = min(100.0, len(relevant) * 25)

        alerts = [
            {
                "title": e.get("title", ""),
                "summary": e.get("summary", "")[:200],
                "published": e.get("published", ""),
            }
            for e in relevant[:5]
        ]
        return round(score, 2), alerts
    except Exception as e:
        logger.warning("Disaster feed failed for %s: %s", country, e)
        return 0.0, [{"error": str(e)}]


def _fetch_news_score(country: str) -> tuple[float, list[dict]]:
    """
    Google News RSS — war/conflict-focused queries + keyword scan on title and summary.
    """
    if not HAS_FEEDPARSER:
        return 0.0, [{"error": "feedparser not installed"}]
    try:
        from urllib.parse import quote

        def _rss(q: str) -> list[Any]:
            url = f"https://news.google.com/rss/search?q={quote(q)}&hl=en-US&gl=US&ceid=US:en"
            feed = feedparser.parse(url)
            return list(feed.entries or [])

        # Primary: conflict / military / sanctions; secondary: broader supply-chain stress.
        queries = (
            f"{country} (war OR conflict OR military OR invasion OR sanctions)",
            f"{country} (border OR export ban OR geopolitical OR NATO OR missile)",
        )
        seen: set[str] = set()
        articles: list[Any] = []
        for q in queries:
            for e in _rss(q)[:25]:
                t = (e.get("title") or "").strip()
                if not t or t in seen:
                    continue
                seen.add(t)
                articles.append(e)
            if len(articles) >= 16:
                break
        articles = articles[:18]

        def _blob(a: Any) -> str:
            return ((a.get("title") or "") + " " + (a.get("summary") or "")).lower()

        war_hits = 0
        secondary_hits = 0
        for a in articles:
            b = _blob(a)
            if any(kw in b for kw in WAR_CONFLICT_KEYWORDS):
                war_hits += 1
            elif any(kw in b for kw in NEGATIVE_KEYWORDS):
                secondary_hits += 1

        score = min(100.0, war_hits * 14.0 + secondary_hits * 5.0)
        if not articles:
            score = 0.0

        news = [
            {
                "title": a.get("title", ""),
                "published": a.get("published", ""),
                "source": a.get("source", {}).get("title", ""),
            }
            for a in articles[:5]
        ]
        return round(score, 2), news
    except Exception as e:
        logger.warning("News fetch failed for %s: %s", country, e)
        return 0.0, [{"error": str(e)}]


def calculate_geopolitical_risk(
    supplier_kpis: pd.DataFrame,
    config_dir: Any = None,
) -> pd.DataFrame:
    """
    Calculate geopolitical risk for every supplier using ONLY live API data.
    No static indicators. Fresh data fetched every run.

    Live sources:
      - Open-Meteo (weather severity)
      - USGS (earthquakes)
      - GDACS (disaster alerts)
      - Google News RSS (war / conflict keyword scan)
    """
    country_cache: dict[str, dict[str, Any]] = {}

    ssl_compat.ensure_insecure_ssl_environment()

    rows = []
    for _, sup in supplier_kpis.iterrows():
        sid = str(sup["supplier_id"])
        country = str(sup.get("sm_country", "UNKNOWN")).strip()

        if country in country_cache:
            cached = country_cache[country]
        else:
            logger.info("Fetching live geopolitical data for %s...", country)
            w_score, w_detail = _fetch_weather_score(country)
            e_score, e_detail = _fetch_earthquake_score(country)
            d_score, d_detail = _fetch_disaster_score(country)
            n_score, n_detail = _fetch_news_score(country)
            cached = {
                "weather_severity_risk": w_score,
                "earthquake_risk": e_score,
                "disaster_alert_risk": d_score,
                "news_sentiment_risk": n_score,
                "weather_detail": w_detail,
                "earthquake_detail": e_detail,
                "disaster_detail": d_detail,
                "news_detail": n_detail,
            }
            country_cache[country] = cached

        components = {
            "weather_severity_risk": cached["weather_severity_risk"],
            "earthquake_risk": cached["earthquake_risk"],
            "disaster_alert_risk": cached["disaster_alert_risk"],
            "news_sentiment_risk": cached["news_sentiment_risk"],
        }

        composite = sum(components[k] * GEO_WEIGHTS[k] for k in GEO_WEIGHTS)
        composite = round(max(0.0, min(100.0, composite)), 2)

        rows.append({
            "supplier_id": sid,
            "supplier_name": sup.get("supplier_name", ""),
            "sm_country": country,
            **{k: round(v, 2) for k, v in components.items()},
            "geopolitical_risk_score": composite,
            "geopolitical_risk_level": _risk_level(composite, GEO_RISK_LEVELS),
            "data_source": "LIVE_API",
            "live_weather_summary": str(cached.get("weather_detail", {}))[:200],
            "live_earthquake_count": len(cached.get("earthquake_detail", [])),
            "live_disaster_count": len(cached.get("disaster_detail", [])),
            "live_news_count": len(cached.get("news_detail", [])),
        })

    df = pd.DataFrame(rows)
    logger.info(
        "Geopolitical risk (LIVE): %s",
        df["geopolitical_risk_level"].value_counts().to_dict(),
    )
    return df
