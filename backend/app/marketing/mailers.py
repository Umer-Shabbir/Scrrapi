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

from app.core.config import get_settings
from app.marketing.crypto import decrypt_json, encrypt_json
from app.marketing.gmail_oauth import GmailOAuthError, ensure_valid_gmail_creds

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


def _clean_header(value: str | None) -> str:
    """Collapse CR/LF so scraped tokens cannot break MIME headers or inject headers."""
    if not value:
        return ""
    return " ".join(str(value).replace("\r", " ").replace("\n", " ").split()).strip()


def _gmail_error_detail(resp: httpx.Response) -> str:
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:250]
        if isinstance(err, str) and err.strip():
            return err.strip()[:250]
    return (resp.text or "").replace("\n", " ").strip()[:250]


def build_mime_message(outbound: OutboundEmail) -> tuple[EmailMessage, str]:
    to_addr = _clean_header(outbound.to)
    if not to_addr or "@" not in to_addr:
        raise MailerError(f"Invalid recipient email address: {outbound.to!r}")
    from_addr = _clean_header(outbound.from_email)
    from_name = _clean_header(outbound.from_name)
    subject = _clean_header(outbound.subject)
    in_reply_to = _clean_header(outbound.in_reply_to)
    references = _clean_header(outbound.references)

    msg = EmailMessage()
    domain = from_addr.split("@", 1)[1] if "@" in from_addr else "localhost"
    message_id = _clean_header(outbound.rfc_message_id) or make_msgid(domain=domain)

    msg["Message-ID"] = message_id
    msg["From"] = formataddr((from_name, from_addr)) if from_name else from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    elif in_reply_to:
        msg["References"] = in_reply_to
    unsub_parts: list[str] = []
    if outbound.unsubscribe_url:
        unsub_parts.append(f"<{_clean_header(outbound.unsubscribe_url)}>")
    if outbound.unsubscribe_mailto:
        unsub_parts.append(f"<mailto:{_clean_header(outbound.unsubscribe_mailto)}?subject=Unsubscribe>")
    if unsub_parts:
        msg["List-Unsubscribe"] = ", ".join(unsub_parts)
        if outbound.unsubscribe_url:
            msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    msg.set_content(outbound.body_text or "")
    if outbound.body_html:
        msg.add_alternative(outbound.body_html, subtype="html")
    return msg, message_id


VALID_MAIL_SECURITY_MODES = ("ssl", "starttls", "none")


def _normalize_mail_security(raw: Any, default: str) -> str:
    sec = str(raw if raw is not None else default).strip().lower()
    if not sec:
        return default
    if sec == "tls":
        return "starttls"
    if sec not in VALID_MAIL_SECURITY_MODES:
        raise MailerError(
            f"Invalid mail security mode '{sec}' (expected ssl, starttls, or none)"
        )
    return sec


def _parse_mail_port(raw: Any, default: int, label: str) -> int:
    if raw is None or raw == "":
        return default
    try:
        port = int(raw)
    except (TypeError, ValueError) as exc:
        raise MailerError(f"Invalid {label} port: {raw!r}") from exc
    if port < 1 or port > 65535:
        raise MailerError(f"{label} port must be between 1 and 65535 (got {port})")
    return port


def _format_smtp_error(prefix: str, exc: Exception) -> str:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return f"{prefix}: authentication failed (check username/password or app password)"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return f"{prefix}: recipient rejected by server ({exc.recipients})"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return f"{prefix}: sender rejected by server ({exc.sender})"
    return f"{prefix}: {exc}"


def _open_smtp(creds: dict[str, Any]) -> smtplib.SMTP:
    host = str(creds.get("smtp_host") or "").strip()
    if not host:
        raise MailerError("SMTP host is missing")
    port = _parse_mail_port(creds.get("smtp_port"), 587, "SMTP")
    security = _normalize_mail_security(creds.get("smtp_security"), "starttls")
    if security == "none" and get_settings().env.strip().lower() == "production":
        raise MailerError("Plaintext SMTP (security='none') is disallowed in production")
    username = str(creds.get("smtp_username") or "").strip()
    password = str(creds.get("smtp_password") or "")

    ctx = ssl.create_default_context()
    if security == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=_DEFAULT_TIMEOUT_S, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=_DEFAULT_TIMEOUT_S)
    try:
        server.ehlo()
        if security == "starttls":
            server.starttls(context=ctx)
            server.ehlo()
        if username:
            server.login(username, password)
    except Exception:
        try:
            server.close()
        except Exception:  # noqa: BLE001
            pass
        raise
    return server


def send_via_smtp(creds: dict[str, Any], outbound: OutboundEmail) -> SendResult:
    msg, message_id = build_mime_message(outbound)
    try:
        with _open_smtp(creds) as server:
            server.send_message(msg)
    except MailerError:
        raise
    except (smtplib.SMTPException, OSError) as exc:
        raise MailerError(_format_smtp_error("SMTP send failed", exc)) from exc
    return SendResult(rfc_message_id=message_id, provider_message_id=message_id)


def send_via_gmail_api(
    creds: dict[str, Any], outbound: OutboundEmail
) -> tuple[SendResult, dict[str, Any], bool]:
    try:
        creds, refreshed = ensure_valid_gmail_creds(creds)
    except GmailOAuthError as exc:
        raise MailerError(f"Gmail OAuth error: {exc}") from exc
    access_token = str(creds.get("access_token") or "").strip()
    if not access_token:
        raise MailerError("Gmail OAuth access token is missing; please reconnect the account.")
    msg, message_id = build_mime_message(outbound)
    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    payload: dict[str, Any] = {"raw": raw_b64}
    if outbound.thread_id:
        payload["threadId"] = outbound.thread_id

    try:
        with httpx.Client(timeout=_DEFAULT_TIMEOUT_S) as client:
            resp = client.post(
                f"{GMAIL_API_BASE}/messages/send",
                headers={"Authorization": f"Bearer {access_token}"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise MailerError(f"Gmail API network error: {exc}") from exc

    if resp.status_code >= 400:
        detail = _gmail_error_detail(resp)
        if resp.status_code == 429:
            raise MailerError(f"Gmail API rate limited (429): {detail}")
        if resp.status_code in {401, 403}:
            raise MailerError(f"Gmail API auth error ({resp.status_code}): {detail}")
        raise MailerError(f"Gmail API send failed ({resp.status_code}): {detail}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise MailerError("Gmail API returned a non-JSON response") from exc
    if not isinstance(data, dict):
        raise MailerError("Gmail API returned an unexpected response payload")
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
    except MailerError:
        raise
    except (smtplib.SMTPException, OSError) as exc:
        raise MailerError(_format_smtp_error("SMTP connection failed", exc)) from exc


def open_imap(creds: dict[str, Any]) -> imaplib.IMAP4:
    host = str(creds.get("imap_host") or "").strip()
    if not host:
        raise MailerError("IMAP host is missing")
    port = _parse_mail_port(creds.get("imap_port"), 993, "IMAP")
    security = _normalize_mail_security(creds.get("imap_security"), "ssl")
    username = str(creds.get("imap_username") or creds.get("smtp_username") or "").strip()
    password = str(creds.get("imap_password") or creds.get("smtp_password") or "")

    ctx = ssl.create_default_context()
    if security == "ssl":
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(
            host, port, ssl_context=ctx, timeout=_DEFAULT_TIMEOUT_S
        )
    else:
        client = imaplib.IMAP4(host, port, timeout=_DEFAULT_TIMEOUT_S)
    try:
        if security == "starttls":
            client.starttls(ssl_context=ctx)
        if username:
            client.login(username, password)
    except Exception:
        try:
            client.logout()
        except Exception:  # noqa: BLE001
            pass
        raise
    return client


def test_imap_connection(creds: dict[str, Any]) -> None:
    try:
        client = open_imap(creds)
        try:
            client.select("INBOX", readonly=True)
        finally:
            client.logout()
    except MailerError:
        raise
    except (imaplib.IMAP4.error, OSError) as exc:
        raise MailerError(f"IMAP connection failed: {exc}") from exc


def test_gmail_api_connection(creds: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    try:
        creds, refreshed = ensure_valid_gmail_creds(creds)
    except GmailOAuthError as exc:
        raise MailerError(f"Gmail OAuth error: {exc}") from exc
    access_token = str(creds.get("access_token") or "").strip()
    if not access_token:
        raise MailerError("Gmail OAuth access token is missing; please reconnect the account.")
    try:
        with httpx.Client(timeout=_DEFAULT_TIMEOUT_S) as client:
            resp = client.get(
                f"{GMAIL_API_BASE}/profile",
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except httpx.HTTPError as exc:
        raise MailerError(f"Gmail API network error: {exc}") from exc
    if resp.status_code >= 400:
        raise MailerError(
            f"Gmail API profile check failed ({resp.status_code}): {_gmail_error_detail(resp)}"
        )
    return creds, refreshed
