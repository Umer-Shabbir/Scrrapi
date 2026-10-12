"""Reply & bounce detection for Gmail API (OAuth) and IMAP accounts."""

from __future__ import annotations

import email
import imaplib
import logging
import re
from datetime import datetime, timedelta
from email.header import decode_header
from email.utils import parseaddr
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.marketing import (
    ENROLLMENT_TERMINAL_STATUSES,
    Automation,
    AutomationEnrollment,
    AutomationMessage,
    AutomationNodeQueue,
    AutomationStepLog,
    EmailAccount,
)
from app.marketing.alerts import send_marketing_alert
from app.marketing.batching import delete_queue_row
from app.marketing.circuit_breaker import check_bounce_circuit_breakers
from app.marketing.crypto import decrypt_json, encrypt_json
from app.marketing.gmail_oauth import ensure_valid_gmail_creds
from app.marketing.mailers import GMAIL_API_BASE, MailerError, open_imap
from app.marketing.time_utils import utc_now

logger = logging.getLogger(__name__)

_MAX_IMAP_MESSAGE_BYTES = 5 * 1024 * 1024  # 5 MiB cap before BODY.PEEK[]
_RFC822_SIZE_RE = re.compile(rb"RFC822\.SIZE\s+(\d+)", re.IGNORECASE)
_MSG_ID_RE = re.compile(r"<[^>]+>")
_BOUNCE_SENDER_TOKENS = ("mailer-daemon", "postmaster", "mail-daemon", "no-reply@googlemail")
_BOUNCE_SUBJECT_TOKENS = (
    "delivery status notification",
    "undeliverable",
    "returned mail",
    "mail delivery failed",
    "address not found",
    "delivery incomplete",
)


def extract_message_ids(raw_header: str | None) -> list[str]:
    if not raw_header:
        return []
    matches = _MSG_ID_RE.findall(raw_header)
    if matches:
        return [m.strip().lower() for m in matches]
    parts = [p.strip().lower() for p in raw_header.split() if p.strip()]
    return parts


def _normalize_id(value: str | None) -> str:
    if not value:
        return ""
    v = value.strip().lower()
    if v and not v.startswith("<") and "@" in v:
        return f"<{v}>"
    return v


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(raw):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def is_bounce_message(from_addr: str, subject: str, headers: dict[str, str]) -> bool:
    sender = (from_addr or "").lower()
    subj = (subject or "").lower()
    if any(tok in sender for tok in _BOUNCE_SENDER_TOKENS):
        return True
    if headers.get("x-failed-recipients"):
        return True
    auto_submitted = headers.get("auto-submitted", "").lower()
    if auto_submitted.startswith("auto-replied") and any(
        tok in subj for tok in _BOUNCE_SUBJECT_TOKENS
    ):
        return True
    return any(tok in subj for tok in _BOUNCE_SUBJECT_TOKENS)


def apply_detected_event(
    db: Session,
    *,
    outbound: AutomationMessage,
    direction: str,  # "inbound" | "bounce"
    sender_email: str,
    subject: str,
    body_text: str,
    provider_message_id: str | None,
    rfc_message_id: str | None,
    in_reply_to: str | None,
    occurred_at: datetime | None = None,
) -> bool:
    """Persist a detected reply or bounce once and update enrollment state."""
    if provider_message_id:
        existing = db.execute(
            select(AutomationMessage.id).where(
                AutomationMessage.enrollment_id == outbound.enrollment_id,
                AutomationMessage.direction == direction,
                AutomationMessage.provider_message_id == provider_message_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return False
    elif rfc_message_id:
        existing = db.execute(
            select(AutomationMessage.id).where(
                AutomationMessage.enrollment_id == outbound.enrollment_id,
                AutomationMessage.direction == direction,
                AutomationMessage.rfc_message_id == rfc_message_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return False

    now = occurred_at or utc_now()
    enrollment = db.get(AutomationEnrollment, outbound.enrollment_id)
    automation = db.get(Automation, outbound.automation_id)
    if enrollment is None or automation is None:
        return False

    msg = AutomationMessage(
        automation_id=outbound.automation_id,
        enrollment_id=outbound.enrollment_id,
        node_id=outbound.node_id,
        email_account_id=outbound.email_account_id,
        direction=direction,
        recipient_email=outbound.sender_email or "",
        sender_email=sender_email[:255],
        subject=(subject or "")[:500],
        body_text=body_text or "",
        rfc_message_id=rfc_message_id,
        in_reply_to=in_reply_to or outbound.rfc_message_id,
        provider_message_id=provider_message_id,
        provider_thread_id=outbound.provider_thread_id,
        status="replied" if direction == "inbound" else "bounced",
        sent_at=now,
    )
    try:
        with db.begin_nested():
            db.add(msg)
            db.flush()
    except IntegrityError:
        return False

    if direction == "inbound":
        if enrollment.replied_at is None:
            enrollment.replied_at = now
        outbound.status = "replied"
        outcome = "replied"
        summary = f"Reply detected from {sender_email}"
        if automation.stop_on_reply and enrollment.status not in ENROLLMENT_TERMINAL_STATUSES:
            enrollment.status = "replied"
            enrollment.completed_at = now
            enrollment.next_execute_at = None
            delete_queue_row(db, enrollment)
        elif enrollment.status in {"waiting", "pending", "active"}:
            # Wake immediately so a waiting condition node can branch on has_replied
            enrollment.next_execute_at = now
            q_row = db.execute(
                select(AutomationNodeQueue).where(
                    AutomationNodeQueue.enrollment_id == enrollment.id
                )
            ).scalar_one_or_none()
            if q_row is not None:
                q_row.next_execute_at = now
                q_row.updated_at = now
    else:
        if enrollment.bounced_at is None:
            enrollment.bounced_at = now
        outbound.status = "bounced"
        outcome = "bounced"
        summary = f"Bounce detected for {outbound.recipient_email}"
        if automation.stop_on_bounce and enrollment.status not in ENROLLMENT_TERMINAL_STATUSES:
            enrollment.status = "bounced"
            enrollment.completed_at = now
            enrollment.next_execute_at = None
            delete_queue_row(db, enrollment)
        elif enrollment.status in {"waiting", "pending", "active"}:
            enrollment.next_execute_at = now
            q_row = db.execute(
                select(AutomationNodeQueue).where(
                    AutomationNodeQueue.enrollment_id == enrollment.id
                )
            ).scalar_one_or_none()
            if q_row is not None:
                q_row.next_execute_at = now
                q_row.updated_at = now

    enrollment.updated_at = now
    db.add(
        AutomationStepLog(
            automation_id=outbound.automation_id,
            enrollment_id=outbound.enrollment_id,
            node_id=outbound.node_id,
            node_type="monitor",
            outcome=outcome,
            summary=summary[:500],
            details_json={"from": sender_email, "subject": subject},
            created_at=now,
        )
    )
    db.flush()
    if direction == "inbound":
        send_marketing_alert(
            db,
            "reply",
            f"Reply from {sender_email} on '{automation.name}'",
            {
                "automationId": str(automation.id),
                "enrollmentId": str(enrollment.id),
                "from": sender_email,
                "subject": subject,
            },
        )
    else:
        acc = (
            db.get(EmailAccount, outbound.email_account_id)
            if outbound.email_account_id
            else None
        )
        check_bounce_circuit_breakers(db, account=acc, automation=automation, now_utc=now)
    return True


def _tracked_outbound_messages(db: Session, account_id: Any) -> list[AutomationMessage]:
    cutoff = utc_now() - timedelta(days=30)
    return list(
        db.execute(
            select(AutomationMessage).where(
                AutomationMessage.email_account_id == account_id,
                AutomationMessage.direction == "outbound",
                AutomationMessage.sent_at >= cutoff,
            )
        )
        .scalars()
        .all()
    )


def _poll_gmail_oauth(
    db: Session, account: EmailAccount, creds: dict[str, Any], outbounds: list[AutomationMessage]
) -> dict[str, int]:
    creds, refreshed = ensure_valid_gmail_creds(creds)
    if refreshed:
        account.credentials_encrypted = encrypt_json(creds)

    by_thread: dict[str, AutomationMessage] = {}
    for msg in outbounds:
        if msg.provider_thread_id:
            by_thread[msg.provider_thread_id] = msg

    replies = 0
    bounces = 0
    own_email = account.email_address.lower()
    headers_auth = {"Authorization": f"Bearer {creds['access_token']}"}

    with httpx.Client(timeout=20.0) as client:
        for thread_id, outbound in by_thread.items():
            resp = client.get(
                f"{GMAIL_API_BASE}/threads/{thread_id}",
                headers=headers_auth,
                params={
                    "format": "metadata",
                    "metadataHeaders": [
                        "From",
                        "Subject",
                        "Message-ID",
                        "In-Reply-To",
                        "Auto-Submitted",
                        "X-Failed-Recipients",
                    ],
                },
            )
            if resp.status_code == 404:
                continue
            if resp.status_code >= 400:
                raise MailerError(f"Gmail thread fetch failed ({resp.status_code})")

            thread = resp.json()
            for item in thread.get("messages", []):
                gm_id = item.get("id")
                if gm_id == outbound.provider_message_id:
                    continue
                payload_headers = {
                    h["name"].lower(): h["value"]
                    for h in item.get("payload", {}).get("headers", [])
                    if "name" in h and "value" in h
                }
                _, from_addr = parseaddr(payload_headers.get("from", ""))
                from_addr_lower = from_addr.lower()
                if not from_addr_lower or from_addr_lower == own_email:
                    continue

                subject = payload_headers.get("subject", "")
                bounced = is_bounce_message(from_addr_lower, subject, payload_headers)
                direction = "bounce" if bounced else "inbound"
                recorded = apply_detected_event(
                    db,
                    outbound=outbound,
                    direction=direction,
                    sender_email=from_addr_lower,
                    subject=subject,
                    body_text=item.get("snippet", ""),
                    provider_message_id=gm_id,
                    rfc_message_id=_normalize_id(payload_headers.get("message-id")),
                    in_reply_to=_normalize_id(payload_headers.get("in-reply-to")),
                )
                if recorded:
                    if direction == "bounce":
                        bounces += 1
                    else:
                        replies += 1
            # Commit per thread to avoid holding one long DB transaction across all polls
            db.commit()

    return {"replies": replies, "bounces": bounces}


def _poll_imap(
    db: Session, account: EmailAccount, creds: dict[str, Any], outbounds: list[AutomationMessage]
) -> dict[str, int]:
    by_rfc_id: dict[str, AutomationMessage] = {}
    for msg in outbounds:
        norm = _normalize_id(msg.rfc_message_id)
        if norm:
            by_rfc_id[norm] = msg

    if not by_rfc_id:
        return {"replies": 0, "bounces": 0}

    since_dt = (account.last_reply_sync_at or (utc_now() - timedelta(days=7))) - timedelta(
        days=1
    )
    since_str = since_dt.strftime("%d-%b-%Y")
    own_email = account.email_address.lower()
    replies = 0
    bounces = 0

    client = open_imap(creds)
    try:
        client.select("INBOX", readonly=True)
        status, data = client.search(None, f'(SINCE "{since_str}")')
        if status != "OK" or not data or not data[0]:
            return {"replies": 0, "bounces": 0}

        msg_nums = data[0].split()[-200:]  # bound each poll tick
        for num in msg_nums:
            size_status, size_data = client.fetch(num, "(RFC822.SIZE)")
            if size_status == "OK" and size_data:
                raw_size_meta = (
                    size_data[0]
                    if isinstance(size_data[0], (bytes, bytearray))
                    else (size_data[0][0] if isinstance(size_data[0], tuple) else b"")
                )
                size_match = _RFC822_SIZE_RE.search(bytes(raw_size_meta))
                if size_match and int(size_match.group(1)) > _MAX_IMAP_MESSAGE_BYTES:
                    logger.warning(
                        "skipping oversized IMAP message (%s bytes)", size_match.group(1)
                    )
                    continue
            fetch_status, fetched = client.fetch(num, "(BODY.PEEK[])")
            if fetch_status != "OK" or not fetched:
                continue
            raw_msg = fetched[0][1] if isinstance(fetched[0], tuple) else b""
            if not isinstance(raw_msg, bytes):
                continue
            parsed = email.message_from_bytes(raw_msg)
            headers_map = {k.lower(): _decode_header_value(str(v)) for k, v in parsed.items()}

            _, from_addr = parseaddr(headers_map.get("from", ""))
            from_addr_lower = from_addr.lower()
            if not from_addr_lower or from_addr_lower == own_email:
                continue

            ref_ids = extract_message_ids(headers_map.get("in-reply-to")) + extract_message_ids(
                headers_map.get("references")
            )
            matched: AutomationMessage | None = None
            for ref in ref_ids:
                candidate = by_rfc_id.get(_normalize_id(ref))
                if candidate is not None:
                    matched = candidate
                    break

            if matched is None:
                continue

            body_text = ""
            if parsed.is_multipart():
                for part in parsed.walk():
                    ctype = part.get_content_type()
                    disp = str(part.get("Content-Disposition") or "")
                    if ctype == "text/plain" and "attachment" not in disp.lower():
                        payload = part.get_payload(decode=True)
                        if isinstance(payload, bytes):
                            charset = part.get_content_charset() or "utf-8"
                            body_text = payload.decode(charset, errors="replace").strip()
                            break
            else:
                payload = parsed.get_payload(decode=True)
                if isinstance(payload, bytes):
                    charset = parsed.get_content_charset() or "utf-8"
                    body_text = payload.decode(charset, errors="replace").strip()

            subject = headers_map.get("subject", "")
            bounced = is_bounce_message(from_addr_lower, subject, headers_map)
            direction = "bounce" if bounced else "inbound"
            recorded = apply_detected_event(
                db,
                outbound=matched,
                direction=direction,
                sender_email=from_addr_lower,
                subject=subject,
                body_text=body_text[:20000],
                provider_message_id=None,
                rfc_message_id=_normalize_id(headers_map.get("message-id")),
                in_reply_to=_normalize_id(headers_map.get("in-reply-to")),
            )
            if recorded:
                if direction == "bounce":
                    bounces += 1
                else:
                    replies += 1
    except imaplib.IMAP4.error as exc:
        raise MailerError(f"IMAP sync failed: {exc}") from exc
    finally:
        try:
            client.logout()
        except Exception:  # noqa: BLE001
            pass

    return {"replies": replies, "bounces": bounces}


def poll_account_replies(db: Session, account: EmailAccount) -> dict[str, int]:
    """Poll one connected account for replies and bounces matching outbound sends."""
    outbounds = _tracked_outbound_messages(db, account.id)
    if not outbounds:
        return {"replies": 0, "bounces": 0}

    creds = decrypt_json(account.credentials_encrypted)
    if account.provider == "gmail_oauth":
        stats = _poll_gmail_oauth(db, account, creds, outbounds)
    else:
        if not creds.get("imap_host"):
            return {"replies": 0, "bounces": 0}
        stats = _poll_imap(db, account, creds, outbounds)

    account.last_reply_sync_at = utc_now()
    account.last_error = None
    db.commit()
    return stats
