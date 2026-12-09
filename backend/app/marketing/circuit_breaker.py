"""Warmup ramp-up daily cap math and bounce-rate circuit breakers."""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.marketing import Automation, AutomationMessage, EmailAccount
from app.marketing.alerts import send_marketing_alert

logger = logging.getLogger(__name__)

# Require at least this many outbound sends before tripping a bounce percentage breaker
MIN_SAMPLE_FOR_BREAKER = 10


def effective_daily_limit(account: EmailAccount, now_utc: datetime) -> int:
    """Return today's allowed send cap, applying optional warmup ramp-up."""
    base_cap = max(0, int(account.daily_send_limit or 0))
    if not account.warmup_enabled:
        return base_cap
    started = account.warmup_started_at or account.created_at or now_utc
    days_active = max(0, (now_utc.date() - started.date()).days)
    ramped = max(1, int(account.warmup_start_limit or 10)) + (
        days_active * max(0, int(account.warmup_daily_increment or 5))
    )
    if base_cap > 0:
        return min(base_cap, ramped)
    return ramped


def _account_bounce_stats(db: Session, account_id: object) -> tuple[int, int]:
    sent = (
        db.scalar(
            select(func.count())
            .select_from(AutomationMessage)
            .where(
                AutomationMessage.email_account_id == account_id,
                AutomationMessage.direction == "outbound",
                AutomationMessage.status.in_(("sent", "replied", "bounced")),
            )
        )
        or 0
    )
    bounced = (
        db.scalar(
            select(func.count())
            .select_from(AutomationMessage)
            .where(
                AutomationMessage.email_account_id == account_id,
                AutomationMessage.direction == "outbound",
                AutomationMessage.status == "bounced",
            )
        )
        or 0
    )
    return sent, bounced


def _automation_bounce_stats(db: Session, automation_id: object) -> tuple[int, int]:
    sent = (
        db.scalar(
            select(func.count())
            .select_from(AutomationMessage)
            .where(
                AutomationMessage.automation_id == automation_id,
                AutomationMessage.direction == "outbound",
                AutomationMessage.status.in_(("sent", "replied", "bounced")),
            )
        )
        or 0
    )
    bounced = (
        db.scalar(
            select(func.count())
            .select_from(AutomationMessage)
            .where(
                AutomationMessage.automation_id == automation_id,
                AutomationMessage.direction == "outbound",
                AutomationMessage.status == "bounced",
            )
        )
        or 0
    )
    return sent, bounced


def check_bounce_circuit_breakers(
    db: Session,
    *,
    account: EmailAccount | None,
    automation: Automation | None,
    now_utc: datetime,
) -> list[str]:
    """Pause account and/or automation when bounce rate exceeds threshold."""
    tripped: list[str] = []

    if account is not None and account.bounce_pause_threshold_pct > 0:
        sent, bounced = _account_bounce_stats(db, account.id)
        if sent >= MIN_SAMPLE_FOR_BREAKER:
            pct = (bounced / sent) * 100.0
            if pct >= account.bounce_pause_threshold_pct and account.status == "connected":
                reason = (
                    f"Auto-paused by bounce circuit breaker: {pct:.1f}% bounce rate "
                    f"({bounced}/{sent} >= {account.bounce_pause_threshold_pct}%)"
                )
                account.status = "disabled"
                account.paused_reason = reason
                account.last_error = reason
                account.updated_at = now_utc
                tripped.append(f"account:{account.email_address}")
                send_marketing_alert(
                    db,
                    "bounce_pause",
                    f"Email account paused: {account.email_address} ({pct:.1f}% bounce rate)",
                    {"accountId": str(account.id), "bounced": bounced, "sent": sent, "pct": pct},
                )

    if automation is not None and automation.bounce_pause_threshold_pct > 0:
        sent, bounced = _automation_bounce_stats(db, automation.id)
        if sent >= MIN_SAMPLE_FOR_BREAKER:
            pct = (bounced / sent) * 100.0
            if pct >= automation.bounce_pause_threshold_pct and automation.status == "active":
                reason = (
                    f"Auto-paused by bounce circuit breaker: {pct:.1f}% bounce rate "
                    f"({bounced}/{sent} >= {automation.bounce_pause_threshold_pct}%)"
                )
                automation.status = "paused"
                automation.paused_at = now_utc
                automation.paused_reason = reason
                automation.updated_at = now_utc
                tripped.append(f"automation:{automation.name}")
                send_marketing_alert(
                    db,
                    "bounce_pause",
                    f"Automation paused: {automation.name} ({pct:.1f}% bounce rate)",
                    {
                        "automationId": str(automation.id),
                        "bounced": bounced,
                        "sent": sent,
                        "pct": pct,
                    },
                )

    if tripped:
        logger.warning("bounce circuit breaker tripped", extra={"tripped": tripped})
    return tripped
