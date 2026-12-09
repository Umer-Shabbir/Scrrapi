"""Unified email senders and connectivity testers (Gmail API & SMTP/IMAP)."""

from __future__ import annotations

import base64
import imaplib
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import TYPE_CHECKING, Any

import httpx

from app.marketing.crypto import decrypt_json, encrypt_json
from app.marketing.gmail_oauth import ensure_valid_gmail_creds

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.db.models.marketing import EmailAccount

GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
_DEFAULT_TIMEOUT_S = 25


class MailerError(RuntimeError):
    """Raised when sending or testing an email account fails."""


@dataclass(slots=True)
class OutboundEmail:
    to: str
    from_email: str
    subject: str
    body_text: str
    from_name: str | None = None
    body_html: str | None = None
    in_reply_to: str | None = None
    references: str | None = None
    thread_id: str | None = None
    rfc_message_id: str | None = None
    unsubscribe_mailto: str | None = None
    unsubscribe_url: str | None = None


@dataclass(slots=True)
class SendResult:
    rfc_message_id: str
    provider_message_id: str | None = None
    provider_thread_id: str | None = None


def build_mime_message(outbound: OutboundEmail) -> tuple[EmailMessage, str]:
    msg = EmailMessage()
    domain = outbound.from_email.split("@", 1)[1] if "@" in outbound.from_email else "localhost"
    message_id = outbound.rfc_message_id or make_msgid(domain=domain)

    msg["Message-ID"] = message_id
    msg["From"] = (
        formataddr((outbound.from_name, outbound.from_email))
        if outbound.from_name
        else outbound.from_email
    )
    msg["To"] = outbound.to
    msg["Subject"] = outbound.subject
    if outbound.in_reply_to:
        msg["In-Reply-To"] = outbound.in_reply_to
    if outbound.references:
        msg["References"] = outbound.references
    elif outbound.in_reply_to:
        msg["References"] = outbound.in_reply_to
    unsub_parts: list[str] = []
    if outbound.unsubscribe_url:
        unsub_parts.append(f"<{outbound.unsubscribe_url}>")
    if outbound.unsubscribe_mailto:
        unsub_parts.append(f"<mailto:{outbound.unsubscribe_mailto}?subject=Unsubscribe>")
    if unsub_parts:
        msg["List-Unsubscribe"] = ", ".join(unsub_parts)
        if outbound.unsubscribe_url:
            msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    msg.set_content(outbound.body_text or "")
    if outbound.body_html:
        msg.add_alternative(outbound.body_html, subtype="html")
    return msg, message_id


def _open_smtp(creds: dict[str, Any]) -> smtplib.SMTP:
    host = str(creds.get("smtp_host") or "").strip()
    port = int(creds.get("smtp_port") or 587)
    security = str(creds.get("smtp_security") or "starttls").lower()
    username = str(creds.get("smtp_username") or "").strip()
    password = str(creds.get("smtp_password") or "")
    if not host:
        raise MailerError("SMTP host is missing")

    ctx = ssl.create_default_context()
    if security == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=_DEFAULT_TIMEOUT_S, context=ctx)
        server.ehlo()
    else:
        server = smtplib.SMTP(host, port, timeout=_DEFAULT_TIMEOUT_S)
        server.ehlo()
        if security == "starttls":
            server.starttls(context=ctx)
            server.ehlo()

    if username:
        server.login(username, password)
    return server


def send_via_smtp(creds: dict[str, Any], outbound: OutboundEmail) -> SendResult:
    msg, message_id = build_mime_message(outbound)
    try:
        with _open_smtp(creds) as server:
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailerError(f"SMTP send failed: {exc}") from exc
    return SendResult(rfc_message_id=message_id, provider_message_id=message_id)


def send_via_gmail_api(
    creds: dict[str, Any], outbound: OutboundEmail
) -> tuple[SendResult, dict[str, Any], bool]:
    creds, refreshed = ensure_valid_gmail_creds(creds)
    msg, message_id = build_mime_message(outbound)
    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    payload: dict[str, Any] = {"raw": raw_b64}
    if outbound.thread_id:
        payload["threadId"] = outbound.thread_id

    try:
        with httpx.Client(timeout=_DEFAULT_TIMEOUT_S) as client:
            resp = client.post(
                f"{GMAIL_API_BASE}/messages/send",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise MailerError(f"Gmail API network error: {exc}") from exc

    if resp.status_code >= 400:
        raise MailerError(f"Gmail API send failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    return (
        SendResult(
            rfc_message_id=message_id,
            provider_message_id=data.get("id"),
            provider_thread_id=data.get("threadId"),
        ),
        creds,
        refreshed,
    )


def send_for_account(db: Session, account: EmailAccount, outbound: OutboundEmail) -> SendResult:
    creds = decrypt_json(account.credentials_encrypted)
    if account.provider == "gmail_oauth":
        result, updated_creds, refreshed = send_via_gmail_api(creds, outbound)
        if refreshed:
            account.credentials_encrypted = encrypt_json(updated_creds)
            db.flush()
        return result
    return send_via_smtp(creds, outbound)


def test_smtp_connection(creds: dict[str, Any]) -> None:
    try:
        with _open_smtp(creds) as server:
            server.noop()
    except (smtplib.SMTPException, OSError) as exc:
        raise MailerError(f"SMTP connection failed: {exc}") from exc


def open_imap(creds: dict[str, Any]) -> imaplib.IMAP4:
    host = str(creds.get("imap_host") or "").strip()
    port = int(creds.get("imap_port") or 993)
    security = str(creds.get("imap_security") or "ssl").lower()
    username = str(creds.get("imap_username") or creds.get("smtp_username") or "").strip()
    password = str(creds.get("imap_password") or creds.get("smtp_password") or "")
    if not host:
        raise MailerError("IMAP host is missing")

    ctx = ssl.create_default_context()
    if security == "ssl":
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(host, port, ssl_context=ctx)
    else:
        client = imaplib.IMAP4(host, port)
        if security == "starttls":
            client.starttls(ssl_context=ctx)

    if username:
        client.login(username, password)
    return client


def test_imap_connection(creds: dict[str, Any]) -> None:
    try:
        client = open_imap(creds)
        try:
            client.select("INBOX", readonly=True)
        finally:
            client.logout()
    except (imaplib.IMAP4.error, OSError) as exc:
        raise MailerError(f"IMAP connection failed: {exc}") from exc


def test_gmail_api_connection(creds: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    creds, refreshed = ensure_valid_gmail_creds(creds)
    try:
        with httpx.Client(timeout=_DEFAULT_TIMEOUT_S) as client:
            resp = client.get(
                f"{GMAIL_API_BASE}/profile",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
            )
    except httpx.HTTPError as exc:
        raise MailerError(f"Gmail API network error: {exc}") from exc
    if resp.status_code >= 400:
        raise MailerError(f"Gmail API profile check failed ({resp.status_code}): {resp.text[:300]}")
    return creds, refreshed
