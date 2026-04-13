"""
Webhooks + proactive email on high-signal alert events (non-blocking threads).

Env:
  SRM_WEBHOOK_URLS — comma-separated POST targets (JSON body)
  SRM_SMTP_HOST, SRM_SMTP_PORT (default 587), SRM_SMTP_USER, SRM_SMTP_PASSWORD
  SRM_MAIL_FROM, SRM_MAIL_TO — comma-separated recipients
  SRM_MAIL_PROACTIVE=1 — enable proactive mail (default off)
"""

from __future__ import annotations

import json
import logging
import os
import smtplib
import threading
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

logger = logging.getLogger(__name__)


def _webhook_urls() -> list[str]:
    raw = os.environ.get("SRM_WEBHOOK_URLS", "").strip()
    if not raw:
        u = os.environ.get("SRM_WEBHOOK_URL", "").strip()
        return [u] if u else []
    return [x.strip() for x in raw.split(",") if x.strip()]


def _mail_enabled() -> bool:
    return os.environ.get("SRM_MAIL_PROACTIVE", "").strip().lower() in ("1", "true", "yes", "on")


def _severity_triggers_webhook(sev: str | None) -> bool:
    s = (sev or "").strip().lower()
    return s in ("high", "critical")


def emit_alert_created(
    alert: dict[str, Any],
    *,
    correlation_id: str | None = None,
) -> None:
    """Fire-and-forget: AUTO alerts always; MANUAL only if severity high/critical."""
    at = str(alert.get("alert_type") or "").upper()
    sev = alert.get("severity")
    if at != "AUTO" and not _severity_triggers_webhook(str(sev) if sev else None):
        return

    payload = {
        "event": "alert.created",
        "correlation_id": correlation_id,
        "alert": {
            "id": alert.get("id"),
            "public_id": alert.get("public_id"),
            "alert_type": alert.get("alert_type"),
            "severity": alert.get("severity"),
            "title": alert.get("title"),
            "supplier_id": alert.get("supplier_id"),
            "status": alert.get("status"),
            "created_at": alert.get("created_at"),
        },
    }

    for url in _webhook_urls():
        threading.Thread(target=_post_webhook, args=(url, payload), daemon=True).start()

    if _mail_enabled():
        threading.Thread(target=_send_proactive_mail, args=(alert, correlation_id, payload), daemon=True).start()


def _post_webhook(url: str, payload: dict[str, Any]) -> None:
    try:
        import requests

        r = requests.post(
            url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=float(os.environ.get("SRM_WEBHOOK_TIMEOUT_SEC", "8") or 8),
        )
        if r.status_code >= 400:
            logger.warning("webhook %s → HTTP %s", url, r.status_code)
        else:
            logger.info("webhook delivered event=%s → %s", payload.get("event"), url)
    except Exception:
        logger.exception("webhook failed: %s", url)


def _send_proactive_mail(
    alert: dict[str, Any],
    correlation_id: str | None,
    payload: dict[str, Any],
) -> None:
    host = os.environ.get("SRM_SMTP_HOST", "").strip()
    if not host:
        return
    port = int(os.environ.get("SRM_SMTP_PORT", "587") or 587)
    user = os.environ.get("SRM_SMTP_USER", "").strip()
    password = os.environ.get("SRM_SMTP_PASSWORD", "").strip()
    from_addr = os.environ.get("SRM_MAIL_FROM", user).strip()
    to_raw = os.environ.get("SRM_MAIL_TO", "").strip()
    if not from_addr or not to_raw:
        logger.warning("proactive mail skipped: SRM_MAIL_FROM / SRM_MAIL_TO not set")
        return
    recipients = [x.strip() for x in to_raw.split(",") if x.strip()]

    subj = f"[SRM] {alert.get('alert_type')} alert: {str(alert.get('title') or '')[:120]}"
    body = (
        f"Supply Risk Management — proactive notification\n\n"
        f"Correlation-ID: {correlation_id or 'n/a'}\n\n"
        f"{json.dumps(payload, indent=2, default=str)[:8000]}\n"
    )
    msg = MIMEMultipart()
    msg["Subject"] = subj
    msg["From"] = from_addr
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(body, "plain", "utf-8"))

    try:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            if os.environ.get("SRM_SMTP_STARTTLS", "1").strip().lower() in ("1", "true", "yes"):
                smtp.starttls()
            if user and password:
                smtp.login(user, password)
            smtp.sendmail(from_addr, recipients, msg.as_string())
        logger.info("proactive mail sent for alert id=%s", alert.get("id"))
    except Exception:
        logger.exception("proactive mail failed")
