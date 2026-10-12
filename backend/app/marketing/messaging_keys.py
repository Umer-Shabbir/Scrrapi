"""Runtime + .env lookup and masked reporting for Messaging, Social DM & Sheets/Airtable keys."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models.setting import AppSetting
from app.marketing.crypto import CredentialCryptoError, decrypt_secret, encrypt_secret
from app.marketing.time_utils import utc_now

_ENC_PREFIX = "enc:v1:"

# (api_field, app_setting_key, settings_attr, group, is_secret)
MESSAGING_KEY_SPECS: list[tuple[str, str, str, str, bool]] = [
    # Meta WhatsApp Cloud API
    (
        "metaWhatsappAccessToken",
        "msg_meta_whatsapp_access_token",
        "meta_whatsapp_access_token",
        "whatsapp_meta",
        True,
    ),
    (
        "metaWhatsappPhoneNumberId",
        "msg_meta_whatsapp_phone_number_id",
        "meta_whatsapp_phone_number_id",
        "whatsapp_meta",
        False,
    ),
    (
        "metaWhatsappVerifyToken",
        "msg_meta_whatsapp_verify_token",
        "meta_whatsapp_verify_token",
        "whatsapp_meta",
        True,
    ),
    (
        "metaWhatsappAppSecret",
        "msg_meta_whatsapp_app_secret",
        "meta_whatsapp_app_secret",
        "whatsapp_meta",
        True,
    ),
    # Twilio WhatsApp API
    ("twilioAccountSid", "msg_twilio_account_sid", "twilio_account_sid", "whatsapp_twilio", False),
    ("twilioAuthToken", "msg_twilio_auth_token", "twilio_auth_token", "whatsapp_twilio", True),
    (
        "twilioWhatsappFrom",
        "msg_twilio_whatsapp_from",
        "twilio_whatsapp_from",
        "whatsapp_twilio",
        False,
    ),
    # Social DM APIs
    ("unipileApiKey", "msg_unipile_api_key", "unipile_api_key", "social_dm", True),
    ("unipileDsn", "msg_unipile_dsn", "unipile_dsn", "social_dm", False),
    ("unipileAccountId", "msg_unipile_account_id", "unipile_account_id", "social_dm", False),
    ("heyreachApiKey", "msg_heyreach_api_key", "heyreach_api_key", "social_dm", True),
    ("heyreachCampaignId", "msg_heyreach_campaign_id", "heyreach_campaign_id", "social_dm", False),
    # Google Sheets & Airtable
    ("airtableApiKey", "msg_airtable_api_key", "airtable_api_key", "sheets", True),
    (
        "googleSheetsCredentialsJson",
        "msg_google_sheets_credentials_json",
        "google_sheets_credentials_json",
        "sheets",
        True,
    ),
]

_BY_API_FIELD = {spec[0]: spec for spec in MESSAGING_KEY_SPECS}


def _read_setting_value(raw: str | None, is_secret: bool) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if is_secret and cleaned.startswith(_ENC_PREFIX):
        try:
            return decrypt_secret(cleaned[len(_ENC_PREFIX) :]).strip() or None
        except CredentialCryptoError:
            return None
    # Backward-compatible read for legacy plaintext rows until re-saved.
    return cleaned


def get_messaging_key(db: Session, api_field: str) -> str | None:
    """Resolve a messaging/integration value from AppSetting first, falling back to env."""
    spec = _BY_API_FIELD.get(api_field)
    if spec is None:
        return None
    _, db_key, env_attr, _, is_secret = spec
    row = db.get(AppSetting, db_key)
    if row is not None and row.value.strip():
        return _read_setting_value(row.value, is_secret)
    val = getattr(get_settings(), env_attr, None)
    return val.strip() if isinstance(val, str) and val.strip() else None


def set_messaging_key(db: Session, api_field: str, value: str | None) -> None:
    spec = _BY_API_FIELD.get(api_field)
    if spec is None:
        raise ValueError(f"Unknown messaging key: {api_field}")
    _, db_key, _, _, is_secret = spec
    cleaned = (value or "").strip()
    row = db.get(AppSetting, db_key)
    if not cleaned:
        if row is not None:
            db.delete(row)
    else:
        stored = f"{_ENC_PREFIX}{encrypt_secret(cleaned)}" if is_secret else cleaned
        if row is None:
            db.add(AppSetting(key=db_key, value=stored, updated_at=utc_now()))
        else:
            row.value = stored
            row.updated_at = utc_now()
    db.commit()


def _mask(secret: str | None) -> str | None:
    if not secret:
        return None
    if len(secret) <= 8:
        return "•" * len(secret)
    return f"{secret[:3]}{'•' * 8}{secret[-3:]}"


def get_messaging_key_status(db: Session) -> dict[str, object]:
    """Return masked messaging/sheets key status (never exposes full secrets)."""
    keys: dict[str, dict[str, object]] = {}
    for api_field, db_key, env_attr, group, is_secret in MESSAGING_KEY_SPECS:
        row = db.get(AppSetting, db_key)
        db_val = _read_setting_value(row.value if row is not None else None, is_secret)
        env_raw = getattr(get_settings(), env_attr, None)
        env_val = env_raw.strip() if isinstance(env_raw, str) and env_raw.strip() else None
        effective = db_val or env_val
        keys[api_field] = {
            "configured": bool(effective),
            "source": "settings" if db_val else ("env" if env_val else None),
            "masked": _mask(effective) if is_secret else effective,
            "value": None if is_secret else effective,
            "group": group,
            "isSecret": is_secret,
        }

    # Also surface whether a Sheets credentials file path is configured via env.
    sheets_path = get_settings().google_sheets_credentials_path
    meta_ready = bool(
        get_messaging_key(db, "metaWhatsappAccessToken")
        and get_messaging_key(db, "metaWhatsappPhoneNumberId")
    )
    twilio_ready = bool(
        get_messaging_key(db, "twilioAccountSid")
        and get_messaging_key(db, "twilioAuthToken")
        and get_messaging_key(db, "twilioWhatsappFrom")
    )
    unipile_ready = bool(
        get_messaging_key(db, "unipileApiKey")
        and get_messaging_key(db, "unipileDsn")
        and get_messaging_key(db, "unipileAccountId")
    )
    heyreach_ready = bool(get_messaging_key(db, "heyreachApiKey"))
    airtable_ready = bool(get_messaging_key(db, "airtableApiKey"))
    sheets_ready = bool(
        get_messaging_key(db, "googleSheetsCredentialsJson")
        or (sheets_path and sheets_path.strip())
    )

    return {
        "keys": keys,
        "ready": {
            "metaWhatsapp": meta_ready,
            "twilioWhatsapp": twilio_ready,
            "unipile": unipile_ready,
            "heyreach": heyreach_ready,
            "airtable": airtable_ready,
            "googleSheets": sheets_ready,
        },
        "googleSheetsEnvPathConfigured": bool(sheets_path and sheets_path.strip()),
    }
