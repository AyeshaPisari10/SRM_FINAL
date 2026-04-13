"""
Corporate / TLS-inspection workarounds for outbound HTTPS (yfinance, APIs, RSS).

Set SRM_INSECURE_SSL=1 (or YFINANCE_INSECURE_SSL=1) only on locked-down networks
where certificate verification fails. Prefer fixing trust store (e.g. REQUESTS_CA_BUNDLE
pointing to your corporate root) when possible — disabling verification is insecure.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import requests

_TRUTHY = frozenset({"1", "true", "yes", "on"})

_ssl_patched = False
_unverified_session: Any = None
_yfinance_curl_session: Any = None


def insecure_ssl_enabled() -> bool:
    v = (
        os.environ.get("SRM_INSECURE_SSL", "")
        or os.environ.get("YFINANCE_INSECURE_SSL", "")
    ).strip().lower()
    return v in _TRUTHY


def ensure_insecure_ssl_environment() -> None:
    """Apply global SSL relax + urllib3 warning suppression once (when env flag is set)."""
    global _ssl_patched
    if _ssl_patched or not insecure_ssl_enabled():
        return
    _ssl_patched = True
    try:
        import ssl

        ssl._create_default_https_context = ssl._create_unverified_context  # type: ignore[attr-defined]
    except Exception:
        pass
    try:
        import urllib3

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    except Exception:
        pass


def get_yfinance_session():
    """
    Session for yfinance.Ticker(..., session=...).

    yfinance uses curl_cffi (libcurl), not stdlib requests — SSL verify=False must be set
    on a curl_cffi Session. Stdlib requests.Session is rejected by yfinance.
    """
    global _yfinance_curl_session
    if not insecure_ssl_enabled():
        return None
    ensure_insecure_ssl_environment()
    if _yfinance_curl_session is None:
        try:
            from curl_cffi import requests as curl_requests
        except ImportError:
            return None
        _yfinance_curl_session = curl_requests.Session(impersonate="chrome", verify=False)
    return _yfinance_curl_session


def get_unverified_requests_session():
    """Shared stdlib requests.Session with verify=False for Finnhub, Open-Meteo, USGS, etc."""
    global _unverified_session
    if not insecure_ssl_enabled():
        return None
    ensure_insecure_ssl_environment()
    if _unverified_session is None:
        import requests

        _unverified_session = requests.Session()
        _unverified_session.verify = False
    return _unverified_session


def http_get(url: str, **kwargs: Any):
    """requests.get with optional verify=False when insecure SSL mode is enabled."""
    import requests

    if "timeout" not in kwargs:
        try:
            from analytics.http_timeout import outbound_timeout_sec

            kwargs["timeout"] = outbound_timeout_sec()
        except Exception:
            kwargs["timeout"] = 12.0
    sess = get_unverified_requests_session()
    if sess is not None:
        return sess.get(url, **kwargs)
    return requests.get(url, **kwargs)
