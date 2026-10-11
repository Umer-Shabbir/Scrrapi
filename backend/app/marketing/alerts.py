"""Runtime settings and webhook alerts for Marketing events."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.db.models.setting import AppSetting
from app.marketing.time_utils import utc_now
from app.marketing.webhook import safe_httpx_request, validate_webhook_url

logger = logging.getLogger(__name__)

ALERT_WEBHOOK_URL_KEY = "marketing_alert_webhook_url"
ALERT_ON_REPLY_KEY = "marketing_alert_on_reply"
ALERT_ON_ACCOUNT_ERROR_KEY = "marketing_alert_on_account_error"
ALERT_ON_BOUNCE_PAUSE_KEY = "marketing_alert_on_bounce_pause"

_TRUE_SET = {"1", "true", "yes", "on"}


def _get_str(db: Session, key: str) -> str:
    row = db.get(AppSetting, key)
    return (row.value if row else "").strip()


def _get_bool(db: Session, key: str, default: bool = True) -> bool:
    row = db.get(AppSetting, key)
    if row is None:
        return default
    return row.value.strip().lower() in _TRUE_SET


def _set_val(db: Session, key: str, value: str) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value, updated_at=utc_now()))
    else:
        row.value = value
        row.updated_at = utc_now()
    db.commit()


def get_alert_settings(db: Session) -> dict[str, Any]:
    return {
        "webhookUrl": _get_str(db, ALERT_WEBHOOK_URL_KEY),
        "alertOnReply": _get_bool(db, ALERT_ON_REPLY_KEY, True),
        "alertOnAccountError": _get_bool(db, ALERT_ON_ACCOUNT_ERROR_KEY, True),
        "alertOnBouncePause": _get_bool(db, ALERT_ON_BOUNCE_PAUSE_KEY, True),
    }


def save_alert_settings(
    db: Session,
    *,
    webhook_url: str | None = None,
    alert_on_reply: bool | None = None,
    alert_on_account_error: bool | None = None,
    alert_on_bounce_pause: bool | None = None,
) -> dict[str, Any]:
    if webhook_url is not None:
        cleaned = webhook_url.strip()
        if cleaned:
            safe_url, err = validate_webhook_url(cleaned, resolve_dns=True)
            if err or not safe_url:
                raise ValueError(err or "Invalid webhook URL")
            _set_val(db, ALERT_WEBHOOK_URL_KEY, safe_url)
        else:
            _set_val(db, ALERT_WEBHOOK_URL_KEY, "")
    if alert_on_reply is not None:
        _set_val(db, ALERT_ON_REPLY_KEY, "true" if alert_on_reply else "false")
    if alert_on_account_error is not None:
        _set_val(db, ALERT_ON_ACCOUNT_ERROR_KEY, "true" if alert_on_account_error else "false")
    if alert_on_bounce_pause is not None:
        _set_val(db, ALERT_ON_BOUNCE_PAUSE_KEY, "true" if alert_on_bounce_pause else "false")
    return get_alert_settings(db)


def send_marketing_alert(
    db: Session,
    event: str,  # "reply" | "account_error" | "bounce_pause" | "test"
    title: str,
    details: dict[str, Any] | None = None,
) -> bool:
    """Best-effort JSON webhook POST compatible with Slack, Discord, and Zapier."""
    cfg = get_alert_settings(db)
    url = cfg["webhookUrl"]
    if not url:
        return False
    safe_url, url_err = validate_webhook_url(url, resolve_dns=True)
    if url_err or not safe_url:
        logger.warning(
            "marketing alert webhook blocked by SSRF check: %s",
            url_err,
            extra={"event": event},
        )
        return False
    if event == "reply" and not cfg["alertOnReply"]:
        return False
    if event == "account_error" and not cfg["alertOnAccountError"]:
        return False
    if event == "bounce_pause" and not cfg["alertOnBouncePause"]:
        return False

    body = {
        "event": f"marketing.{event}",
        "title": title,
        "text": title,  # Slack-compatible
        "content": title,  # Discord-compatible
        "details": details or {},
        "timestamp": utc_now().isoformat() + "Z",
    }
    try:
        resp, _ = safe_httpx_request(
            "POST",
            safe_url,
            json=body,
            timeout=8.0,
            max_redirects=0,
            max_bytes=64 * 1024,
            resolve_dns=True,
        )
        return resp.status_code < 400
    except Exception:  # noqa: BLE001 -- alerts must never break email engine
        logger.warning("marketing alert webhook failed", exc_info=True, extra={"event": event})
        return False
