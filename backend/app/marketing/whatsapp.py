"""WhatsApp Cloud API (Meta) & Twilio WhatsApp outbound sending + inbound webhook helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from sqlalchemy.orm import Session

from app.db.models.result import Result
from app.marketing.messaging_keys import get_messaging_key

OPT_OUT_KEYWORDS = frozenset({"stop", "stopall", "unsubscribe", "cancel", "end", "quit"})

_WA_DIGITS_RE = re.compile(r"\D+")


def normalize_phone_digits(raw: str | None) -> str | None:
    """Extract clean international digits from a phone string or WhatsApp link."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    # Strip trailing comma-separated values
    if "," in text:
        text = text.split(",", 1)[0].strip()
    # Handle whatsapp: prefix from Twilio
    if text.lower().startswith("whatsapp:"):
        text = text[9:].strip()
    # Handle wa.me / api.whatsapp.com URLs
    if "whatsapp" in text.lower() or "wa.me" in text.lower():
        if not text.startswith(("http://", "https://")):
            text = "https://" + text
        try:
            parsed = urlparse(text)
            qs = parse_qs(parsed.query)
            if qs.get("phone"):
                text = qs["phone"][0]
            else:
                path_part = parsed.path.strip("/").split("/")[0]
                if path_part:
                    text = path_part
        except ValueError:
            pass
    digits = _WA_DIGITS_RE.sub("", text)
    if digits.startswith("00") and len(digits) > 9:
        digits = digits[2:]
    if len(digits) < 7 or len(digits) > 15:
        return None
    return digits


def extract_whatsapp_phone(
    result: Result,
    *,
    fallback_mobile: bool = True,
    fallback_phone: bool = True,
) -> tuple[str | None, str | None]:
    """Return `(e164_phone_with_plus, source_field)` from a lead Result."""
    candidates: list[tuple[str, str | None]] = [("whatsapp", getattr(result, "whatsapp", None))]
    if fallback_mobile:
        candidates.append(("mobile_phone", getattr(result, "mobile_phone", None)))
    if fallback_phone:
        candidates.append(("phone", getattr(result, "phone", None)))
    for field_name, raw_val in candidates:
        if not raw_val:
            continue
        for part in str(raw_val).split(","):
            digits = normalize_phone_digits(part)
            if digits:
                return f"+{digits}", field_name
    return None, None


def is_opt_out_text(body: str | None) -> bool:
    cleaned = re.sub(r"[^a-zA-Z\s]", "", str(body or "")).strip().lower()
    if not cleaned:
        return False
    first_word = cleaned.split()[0]
    return cleaned in OPT_OUT_KEYWORDS or (first_word in OPT_OUT_KEYWORDS and len(cleaned) <= 20)


def verify_meta_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    if not signature_header or not app_secret:
        return False
    expected = "sha256=" + hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def verify_twilio_signature(
    url: str,
    form_params: dict[str, Any],
    signature_header: str | None,
    auth_token: str,
) -> bool:
    """Verify Twilio `X-Twilio-Signature` header using HMAC-SHA1 (fail-closed)."""
    if not signature_header or not auth_token or not url:
        return False
    s = url + "".join(f"{k}{form_params[k]}" for k in sorted(form_params))
    digest = hmac.new(auth_token.encode("utf-8"), s.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature_header.strip())


def _parse_template_params(raw: str | list[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [p.strip() for p in str(raw).split(",") if p.strip()]


def _format_provider_error(resp: httpx.Response, label: str) -> str:
    detail = ""
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            detail = str(err["message"])[:250]
        elif isinstance(err, str) and err.strip():
            detail = err.strip()[:250]
        elif payload.get("message"):
            detail = str(payload["message"])[:250]
    if not detail:
        detail = (resp.text or "").replace("\n", " ").strip()[:250]
    if resp.status_code == 429:
        return f"{label} rate limited (HTTP 429): {detail}"
    if resp.status_code in {401, 403}:
        return f"{label} auth error (HTTP {resp.status_code}): {detail}"
    return f"{label} HTTP {resp.status_code}: {detail}"


def send_meta_whatsapp(
    *,
    access_token: str,
    phone_number_id: str,
    to_e164: str,
    message_mode: str = "text",
    body_text: str = "",
    template_name: str | None = None,
    template_lang: str = "en_US",
    template_params: list[str] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    to_digits = _WA_DIGITS_RE.sub("", to_e164 or "")
    if len(to_digits) < 7 or len(to_digits) > 15:
        return {
            "ok": False,
            "provider": "meta",
            "provider_message_id": None,
            "error": f"Invalid WhatsApp recipient number: {to_e164!r}",
        }
    if not access_token.strip() or not phone_number_id.strip():
        return {
            "ok": False,
            "provider": "meta",
            "provider_message_id": None,
            "error": "Meta WhatsApp access token or phone number ID is missing",
        }
    mode = (message_mode or "text").strip().lower()
    if mode == "template":
        tpl = (template_name or "").strip()
        if not tpl:
            return {
                "ok": False,
                "provider": "meta",
                "provider_message_id": None,
                "error": "Meta WhatsApp template name is required in template mode",
            }
        components: list[dict[str, Any]] = []
        if template_params:
            components.append(
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": p} for p in template_params],
                }
            )
        payload: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "template",
            "template": {
                "name": tpl,
                "language": {"code": (template_lang or "en_US").strip()},
                **({"components": components} if components else {}),
            },
        }
    else:
        body_clean = (body_text or "").strip()
        if not body_clean:
            return {
                "ok": False,
                "provider": "meta",
                "provider_message_id": None,
                "error": "WhatsApp message body cannot be empty",
            }
        payload = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "text",
            "text": {"preview_url": False, "body": body_clean[:4096]},
        }

    url = f"https://graph.facebook.com/v20.0/{phone_number_id.strip()}/messages"
    headers = {
        "Authorization": f"Bearer {access_token.strip()}",
        "Content-Type": "application/json",
    }
    resp = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    if resp.status_code >= 400:
        return {
            "ok": False,
            "provider": "meta",
            "provider_message_id": None,
            "error": _format_provider_error(resp, "Meta WhatsApp"),
        }
    try:
        data = resp.json() if resp.content else {}
    except ValueError:
        data = {}
    msg_id = None
    messages = data.get("messages") if isinstance(data, dict) else None
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        msg_id = messages[0].get("id")
    return {
        "ok": True,
        "provider": "meta",
        "provider_message_id": str(msg_id) if msg_id else None,
        "error": None,
    }


def send_twilio_whatsapp(
    *,
    account_sid: str,
    auth_token: str,
    from_number: str,
    to_e164: str,
    message_mode: str = "text",
    body_text: str = "",
    content_sid: str | None = None,
    template_params: list[str] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    to_digits = _WA_DIGITS_RE.sub("", to_e164 or "")
    if len(to_digits) < 7 or len(to_digits) > 15:
        return {
            "ok": False,
            "provider": "twilio",
            "provider_message_id": None,
            "error": f"Invalid WhatsApp recipient number: {to_e164!r}",
        }
    if not account_sid.strip() or not auth_token.strip() or not from_number.strip():
        return {
            "ok": False,
            "provider": "twilio",
            "provider_message_id": None,
            "error": "Twilio account SID, auth token, or From number is missing",
        }
    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid.strip()}/Messages.json"
    from_clean = from_number.strip()
    if not from_clean.lower().startswith("whatsapp:"):
        from_clean = f"whatsapp:{from_clean if from_clean.startswith('+') else '+' + from_clean}"
    form: dict[str, str] = {
        "From": from_clean,
        "To": f"whatsapp:+{to_digits}",
    }
    mode = (message_mode or "text").strip().lower()
    if mode == "template":
        sid = (content_sid or "").strip()
        if not sid:
            return {
                "ok": False,
                "provider": "twilio",
                "provider_message_id": None,
                "error": "Twilio Content SID is required in template mode",
            }
        form["ContentSid"] = sid
        if template_params:
            form["ContentVariables"] = json.dumps(
                {str(i + 1): p for i, p in enumerate(template_params)}
            )
    else:
        body_clean = (body_text or "").strip()
        if not body_clean:
            return {
                "ok": False,
                "provider": "twilio",
                "provider_message_id": None,
                "error": "WhatsApp message body cannot be empty",
            }
        form["Body"] = body_clean[:1600]

    resp = httpx.post(
        url, auth=(account_sid.strip(), auth_token.strip()), data=form, timeout=timeout
    )
    if resp.status_code >= 400:
        return {
            "ok": False,
            "provider": "twilio",
            "provider_message_id": None,
            "error": _format_provider_error(resp, "Twilio WhatsApp"),
        }
    try:
        data = resp.json() if resp.content else {}
    except ValueError:
        data = {}
    sid_val = data.get("sid") if isinstance(data, dict) else None
    return {
        "ok": True,
        "provider": "twilio",
        "provider_message_id": str(sid_val) if sid_val else None,
        "error": None,
    }


def resolve_whatsapp_provider(db: Session, requested: str = "auto") -> str | None:
    req = (requested or "auto").strip().lower()
    meta_ok = bool(
        get_messaging_key(db, "metaWhatsappAccessToken")
        and get_messaging_key(db, "metaWhatsappPhoneNumberId")
    )
    twilio_ok = bool(
        get_messaging_key(db, "twilioAccountSid")
        and get_messaging_key(db, "twilioAuthToken")
        and get_messaging_key(db, "twilioWhatsappFrom")
    )
    if req == "meta":
        return "meta" if meta_ok else None
    if req == "twilio":
        return "twilio" if twilio_ok else None
    if meta_ok:
        return "meta"
    if twilio_ok:
        return "twilio"
    return None


def send_whatsapp_for_node(
    db: Session,
    *,
    to_e164: str,
    provider: str = "auto",
    message_mode: str = "text",
    body_text: str = "",
    template_name: str | None = None,
    template_lang: str = "en_US",
    template_params: list[str] | str | None = None,
    content_sid: str | None = None,
) -> dict[str, Any]:
    chosen = resolve_whatsapp_provider(db, provider)
    if chosen is None:
        req = (provider or "auto").strip().lower()
        return {
            "ok": False,
            "skipped": True,
            "provider": req if req in {"meta", "twilio"} else None,
            "provider_message_id": None,
            "error": (
                "WhatsApp credentials not configured. "
                "Add Meta Cloud API or Twilio WhatsApp keys in Automations → Settings."
            ),
        }

    params = _parse_template_params(template_params)
    try:
        if chosen == "meta":
            res = send_meta_whatsapp(
                access_token=get_messaging_key(db, "metaWhatsappAccessToken") or "",
                phone_number_id=get_messaging_key(db, "metaWhatsappPhoneNumberId") or "",
                to_e164=to_e164,
                message_mode=message_mode,
                body_text=body_text,
                template_name=template_name,
                template_lang=template_lang,
                template_params=params,
            )
        else:
            res = send_twilio_whatsapp(
                account_sid=get_messaging_key(db, "twilioAccountSid") or "",
                auth_token=get_messaging_key(db, "twilioAuthToken") or "",
                from_number=get_messaging_key(db, "twilioWhatsappFrom") or "",
                to_e164=to_e164,
                message_mode=message_mode,
                body_text=body_text,
                content_sid=content_sid or template_name,
                template_params=params,
            )
        return {**res, "skipped": False}
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "skipped": False,
            "provider": chosen,
            "provider_message_id": None,
            "error": f"WhatsApp request error: {exc}",
        }


def parse_meta_webhook_events(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract inbound messages from Meta WhatsApp Cloud API webhook payload."""
    events: list[dict[str, Any]] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            metadata = value.get("metadata") or {}
            phone_number_id = metadata.get("phone_number_id")
            to_phone = metadata.get("display_phone_number") or phone_number_id
            for msg in value.get("messages") or []:
                if not isinstance(msg, dict):
                    continue
                from_raw = msg.get("from")
                digits = normalize_phone_digits(from_raw)
                msg_type = str(msg.get("type") or "")
                body = ""
                if msg_type == "text":
                    body = str((msg.get("text") or {}).get("body") or "")
                elif msg_type == "button":
                    body = str((msg.get("button") or {}).get("text") or "")
                elif msg_type == "interactive":
                    inter = msg.get("interactive") or {}
                    body = str(
                        (inter.get("button_reply") or {}).get("title")
                        or (inter.get("list_reply") or {}).get("title")
                        or ""
                    )
                else:
                    body = f"[{msg_type or 'media'} message]"
                events.append(
                    {
                        "kind": "inbound",
                        "provider": "meta",
                        "from_phone": f"+{digits}" if digits else str(from_raw or ""),
                        "to_phone": str(to_phone or ""),
                        "phone_number_id": str(phone_number_id or "") or None,
                        "body": body,
                        "provider_message_id": str(msg.get("id") or "") or None,
                        "in_reply_to": str((msg.get("context") or {}).get("id") or "") or None,
                    }
                )
    return events


def parse_twilio_webhook_event(form: dict[str, Any]) -> dict[str, Any] | None:
    """Extract inbound WhatsApp reply from Twilio webhook form payload."""
    body = str(form.get("Body") or "")
    from_raw = str(form.get("From") or "")
    if not from_raw and not body:
        return None
    digits = normalize_phone_digits(from_raw)
    to_digits = normalize_phone_digits(str(form.get("To") or ""))
    return {
        "kind": "inbound",
        "provider": "twilio",
        "from_phone": f"+{digits}" if digits else from_raw,
        "to_phone": f"+{to_digits}" if to_digits else str(form.get("To") or ""),
        "body": body,
        "provider_message_id": (
            str(form.get("MessageSid") or form.get("SmsMessageSid") or "") or None
        ),
        "in_reply_to": None,
    }
