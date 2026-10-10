"""Webhook Delivery Log endpoints (SCREENLIST.md §15, drill-down from
Integrations at /integrations/webhooks/:id).

GET  /api/webhook-deliveries/{connection_id}          -> log + endpoint state
POST /api/webhook-deliveries/{connection_id}/replay/{delivery_id} -> retry one
POST /api/webhook-deliveries/{connection_id}/replay-failed         -> retry every recent failure
POST /api/webhook-deliveries/{connection_id}/re-enable             -> clear auto-disable

Mounted separately from app.api.routers.integrations (that router owns the
provider-card/config-panel screen cycle; this one owns the delivery-history
screen cycle -- see webhook_delivery.py's model docstring for why they're
split). Both read the same `IntegrationConnection` row, neither writes to the
other's tables.
"""

import json
import time
import uuid
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_app_db, require_owner
from app.db.models.integration import IntegrationConnection
from app.db.models.user import User
from app.db.models.webhook_delivery import (
    BACKOFF_BASE_MINUTES,
    BACKOFF_CAP_MINUTES,
    BACKOFF_THRESHOLD,
    DISABLE_THRESHOLD,
    WebhookDelivery,
    WebhookEndpointState,
)
from app.marketing.webhook import safe_httpx_request, validate_webhook_url

router = APIRouter()

# How far back "N failed in the last 24h" looks, and how many rows Replay All
# Failed will actually retry in one call -- unbounded would mean one request
# firing thousands of outbound POSTs for a long-dead endpoint.
RECENT_WINDOW = timedelta(hours=24)
REPLAY_ALL_LIMIT = 50


def _get_connection(db: Session, connection_id: str) -> IntegrationConnection:
    """Accepts either the connection's real UUID or the literal provider slug
    "webhooks" -- there is exactly one webhooks connection per install today
    (IntegrationConnection has a unique constraint on `provider`), and the
    frontend's config panel doesn't expose the row's raw id, so its "view
    delivery log" link can only build a URL from what it already has: the
    provider name. Resolving either form here avoids a cross-cutting change
    to that panel's own response shape for one link's sake.
    """
    if connection_id == "webhooks":
        conn = db.execute(
            select(IntegrationConnection).where(IntegrationConnection.provider == "webhooks")
        ).scalar_one_or_none()
    else:
        try:
            conn_uuid = uuid.UUID(connection_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="invalid connection id"
            ) from exc
        conn = db.get(IntegrationConnection, conn_uuid)

    if conn is None or conn.provider != "webhooks":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="webhook not found")
    return conn


def _get_state(
    db: Session, connection_id, *, for_update: bool = False
) -> WebhookEndpointState | None:
    if for_update:
        return db.execute(
            select(WebhookEndpointState)
            .where(WebhookEndpointState.connection_id == connection_id)
            .with_for_update()
        ).scalar_one_or_none()
    return db.get(WebhookEndpointState, connection_id)


def _consecutive_failures(db: Session, connection_id) -> int:
    """How many of the most recent deliveries, read newest-first, failed in a
    row. Stops counting at the first success -- a back-off/disable streak is
    about what's happening *now*, not a lifetime failure count."""
    recent = (
        db.execute(
            select(WebhookDelivery.succeeded)
            .where(WebhookDelivery.connection_id == connection_id)
            .order_by(WebhookDelivery.created_at.desc())
            .limit(DISABLE_THRESHOLD + 1)
        )
        .scalars()
        .all()
    )
    count = 0
    for succeeded in recent:
        if succeeded:
            break
        count += 1
    return count


def _backoff_seconds(consecutive: int) -> int:
    """Exponential from BACKOFF_THRESHOLD, capped -- matches the model
    docstring's note on why this is a formula, not a stored countdown."""
    exponent = max(0, consecutive - BACKOFF_THRESHOLD)
    minutes = min(BACKOFF_CAP_MINUTES, BACKOFF_BASE_MINUTES * (2**exponent))
    return minutes * 60


def _endpoint_status(db: Session, conn: IntegrationConnection) -> dict:
    state = _get_state(db, conn.id)
    if state and state.disabled_at:
        return {
            "kind": "disabled",
            "disabledAt": state.disabled_at.isoformat(),
            "reason": state.disabled_reason,
        }

    consecutive = _consecutive_failures(db, conn.id)
    if consecutive >= BACKOFF_THRESHOLD:
        return {
            "kind": "backing_off",
            "consecutiveFailures": consecutive,
            "nextRetrySeconds": _backoff_seconds(consecutive),
        }
    return {"kind": "all_delivering"}


def _delivery_dict(d: WebhookDelivery) -> dict:
    return {
        "id": str(d.id),
        "event": d.event,
        "statusCode": d.status_code,
        "succeeded": d.succeeded,
        "attempt": d.attempt,
        "attemptMax": d.attempt_max,
        "durationMs": d.duration_ms,
        "requestHeaders": d.request_headers,
        "requestBody": d.request_body,
        "responseBody": d.response_body,
        "error": d.error,
        "createdAt": d.created_at.isoformat(),
    }


@router.get("/{connection_id}")
def get_delivery_log(
    connection_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    conn = _get_connection(db, connection_id)
    total = (
        db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(WebhookDelivery.connection_id == conn.id)
        )
        or 0
    )
    since = datetime.utcnow() - RECENT_WINDOW
    failed_recent = (
        db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(
                WebhookDelivery.connection_id == conn.id,
                WebhookDelivery.succeeded.is_(False),
                WebhookDelivery.created_at >= since,
            )
        )
        or 0
    )
    deliveries = (
        db.execute(
            select(WebhookDelivery)
            .where(WebhookDelivery.connection_id == conn.id)
            .order_by(WebhookDelivery.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )

    config = conn.config or {}
    return {
        "connectionId": str(conn.id),
        "url": config.get("url"),
        "endpointStatus": _endpoint_status(db, conn),
        "failedLast24h": failed_recent,
        "total": total,
        "limit": limit,
        "offset": offset,
        "deliveries": [_delivery_dict(d) for d in deliveries],
    }


def _send(url: str, event: str, payload: dict) -> tuple[int | None, dict | None, str | None, int]:
    """One synchronous delivery attempt with SSRF validation and capped response body."""
    started = time.monotonic()
    safe_url, url_err = validate_webhook_url(url, resolve_dns=True)
    if url_err or not safe_url:
        duration_ms = round((time.monotonic() - started) * 1000)
        return None, None, f"BlockedURL: {url_err}", duration_ms
    try:
        response, raw_body = safe_httpx_request(
            "POST",
            safe_url,
            json=payload,
            timeout=5.0,
            max_redirects=0,
            max_bytes=64 * 1024,
            resolve_dns=True,
        )
        duration_ms = round((time.monotonic() - started) * 1000)
        body: dict | None
        try:
            parsed = json.loads(raw_body.decode("utf-8", errors="replace")) if raw_body else None
            body = parsed if isinstance(parsed, dict) else None
        except ValueError:
            body = None
        return response.status_code, body, None, duration_ms
    except httpx.HTTPError as exc:
        duration_ms = round((time.monotonic() - started) * 1000)
        return None, None, exc.__class__.__name__, duration_ms


def _snapshot_delivery(original: WebhookDelivery) -> dict:
    return {
        "connection_id": original.connection_id,
        "event": original.event,
        "attempt_max": original.attempt_max,
        "request_headers": original.request_headers,
        "request_body": original.request_body,
    }


def _persist_replay_result(
    db: Session,
    snapshot: dict,
    *,
    status_code: int | None,
    response_body: dict | None,
    error: str | None,
    duration_ms: int,
) -> WebhookDelivery:
    succeeded = status_code is not None and 200 <= status_code < 300
    conn_id = snapshot["connection_id"]
    retry = WebhookDelivery(
        connection_id=conn_id,
        event=snapshot["event"],
        status_code=status_code,
        succeeded=succeeded,
        attempt=snapshot["attempt_max"] + 1,
        attempt_max=snapshot["attempt_max"] + 1,
        duration_ms=duration_ms,
        request_headers=snapshot["request_headers"],
        request_body=snapshot["request_body"],
        response_body=response_body,
        error=error,
        created_at=datetime.utcnow(),
    )
    db.add(retry)
    db.flush()  # retry needs an id + committed created_at ordering before recounting the tail

    if succeeded:
        # A successful replay clears both back-off (derived) and a standing disable.
        state = _get_state(db, conn_id, for_update=True)
        if state and state.disabled_at:
            state.disabled_at = None
            state.disabled_reason = None
    else:
        consecutive = _consecutive_failures(db, conn_id)
        if consecutive >= DISABLE_THRESHOLD:
            state = _get_state(db, conn_id, for_update=True)
            if state is None:
                try:
                    with db.begin_nested():
                        state = WebhookEndpointState(connection_id=conn_id)
                        db.add(state)
                        db.flush()
                except IntegrityError:
                    state = _get_state(db, conn_id, for_update=True)
            if state is not None and not state.disabled_at:
                state.disabled_at = datetime.utcnow()
                state.disabled_reason = f"{consecutive} consecutive delivery failures"

    db.commit()
    return retry


def _replay_one(
    db: Session, conn: IntegrationConnection, original: WebhookDelivery
) -> WebhookDelivery:
    config = conn.config or {}
    url = config.get("url")
    if not url:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This webhook has no endpoint URL configured",
        )

    snapshot = _snapshot_delivery(original)
    # Release any active read transaction before making the outbound HTTP call.
    db.commit()
    status_code, response_body, error, duration_ms = _send(
        url, snapshot["event"], snapshot["request_body"]
    )
    return _persist_replay_result(
        db,
        snapshot,
        status_code=status_code,
        response_body=response_body,
        error=error,
        duration_ms=duration_ms,
    )


@router.post("/{connection_id}/replay/{delivery_id}")
def replay_delivery(
    connection_id: str,
    delivery_id: str,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    conn = _get_connection(db, connection_id)
    try:
        delivery_uuid = uuid.UUID(delivery_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="invalid delivery id"
        ) from exc

    original = db.get(WebhookDelivery, delivery_uuid)
    if original is None or original.connection_id != conn.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="delivery not found")

    # Bug fix (SCREENLIST §15): the Figma disabled frame leaves individual row
    # REPLAY links active while only the toolbar action greys out --
    # inconsistent disabled treatment for the same action in two places.
    # Blocking it here, not just in the frontend, means the rule holds even
    # if something calls this endpoint directly.
    state = _get_state(db, conn.id)
    if state and state.disabled_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This webhook is disabled -- re-enable it before replaying",
        )

    retry = _replay_one(db, conn, original)
    return _delivery_dict(retry)


@router.post("/{connection_id}/replay-failed")
def replay_all_failed(
    connection_id: str,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    conn = _get_connection(db, connection_id)
    state = _get_state(db, conn.id)
    if state and state.disabled_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This webhook is disabled -- re-enable it before replaying",
        )
    config = conn.config or {}
    url = config.get("url")
    if not url:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This webhook has no endpoint URL configured",
        )

    since = datetime.utcnow() - RECENT_WINDOW
    failed = (
        db.execute(
            select(WebhookDelivery)
            .where(
                WebhookDelivery.connection_id == conn.id,
                WebhookDelivery.succeeded.is_(False),
                WebhookDelivery.created_at >= since,
            )
            .order_by(WebhookDelivery.created_at.desc())
            .limit(REPLAY_ALL_LIMIT)
        )
        .scalars()
        .all()
    )
    snapshots = [_snapshot_delivery(d) for d in failed]
    # End the DB transaction before running outbound HTTP requests.
    db.commit()

    outcomes = [
        (snap, *_send(url, snap["event"], snap["request_body"])) for snap in snapshots
    ]
    retried = [
        _persist_replay_result(
            db,
            snap,
            status_code=status_code,
            response_body=response_body,
            error=error,
            duration_ms=duration_ms,
        )
        for snap, status_code, response_body, error, duration_ms in outcomes
    ]
    return {
        "replayed": len(retried),
        "succeeded": sum(1 for r in retried if r.succeeded),
        "deliveries": [_delivery_dict(r) for r in retried],
    }


@router.post("/{connection_id}/re-enable")
def re_enable_webhook(
    connection_id: str,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    conn = _get_connection(db, connection_id)
    state = _get_state(db, conn.id, for_update=True)
    if state is None or not state.disabled_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This webhook is not disabled"
        )
    state.disabled_at = None
    state.disabled_reason = None
    db.commit()
    return _endpoint_status(db, conn)
