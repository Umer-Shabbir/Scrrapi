"""Signed one-click unsubscribe tokens and automatic global suppression."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models.marketing import ENROLLMENT_RUNNING_STATUSES, AutomationEnrollment
from app.db.models.result import Result
from app.db.models.suppression import SuppressionEntry
from app.marketing.time_utils import utc_now
from app.scraping.common.suppression import normalize_email

_UNSUB_SCOPE = "marketing_unsubscribe"


class UnsubscribeTokenError(ValueError):
    """Raised when an unsubscribe token is invalid or expired."""


def create_unsubscribe_token(
    *,
    email: str,
    owner_id: str,
    enrollment_id: str | None = None,
    result_id: str | None = None,
    expires_days: int = 180,
) -> str:
    settings = get_settings()
    payload: dict[str, object] = {
        "scope": _UNSUB_SCOPE,
        "email": normalize_email(email),
        "owner_id": owner_id,
        "exp": datetime.now(UTC) + timedelta(days=expires_days),
    }
    if enrollment_id:
        payload["enrollment_id"] = enrollment_id
    if result_id:
        payload["result_id"] = result_id
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_unsubscribe_token(token: str) -> dict[str, str]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        raise UnsubscribeTokenError("Invalid or expired unsubscribe link") from exc
    if payload.get("scope") != _UNSUB_SCOPE or not payload.get("email") or not payload.get(
        "owner_id"
    ):
        raise UnsubscribeTokenError("Malformed unsubscribe token")
    allowed = {"email", "owner_id", "enrollment_id", "result_id"}
    return {k: str(v) for k, v in payload.items() if k in allowed}


def build_unsubscribe_url(
    *,
    email: str,
    owner_id: str,
    enrollment_id: str | None = None,
    result_id: str | None = None,
) -> str:
    settings = get_settings()
    base = settings.marketing_public_base_url.rstrip("/")
    tok = create_unsubscribe_token(
        email=email,
        owner_id=owner_id,
        enrollment_id=enrollment_id,
        result_id=result_id,
    )
    return f"{base}/api/marketing/unsubscribe/{tok}"


def apply_unsubscribe(db: Session, token_data: dict[str, str]) -> str:
    """Add opted-out email to global `SuppressionEntry` and stop active enrollments."""
    email = normalize_email(token_data["email"])
    owner_id = uuid.UUID(token_data["owner_id"])
    now = utc_now()

    existing = db.execute(
        select(SuppressionEntry).where(
            SuppressionEntry.kind == "email",
            SuppressionEntry.value == email,
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            SuppressionEntry(
                kind="email",
                value=email,
                reason="One-click marketing unsubscribe",
                created_by=owner_id,
                created_at=now,
            )
        )

    result_id_raw = token_data.get("result_id")
    if result_id_raw:
        try:
            res = db.get(Result, uuid.UUID(result_id_raw))
            if res is not None:
                res.suppressed = True
        except ValueError:
            pass

    running = (
        db.execute(
            select(AutomationEnrollment).where(
                AutomationEnrollment.recipient_email == email,
                AutomationEnrollment.status.in_(tuple(ENROLLMENT_RUNNING_STATUSES)),
            )
        )
        .scalars()
        .all()
    )
    for enr in running:
        enr.status = "suppressed"
        enr.next_execute_at = None
        enr.completed_at = now
        enr.updated_at = now

    db.commit()
    return email
