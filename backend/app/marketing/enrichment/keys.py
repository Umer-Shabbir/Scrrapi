"""Runtime + .env lookup and masked reporting for Enrichment API keys."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.runtime_settings import (
    get_all_waterfall_provider_keys,
    get_anthropic_api_key,
)
from app.db.models.setting import AppSetting
from app.marketing.crypto import CredentialCryptoError, decrypt_secret, encrypt_secret
from app.marketing.time_utils import utc_now

_ENC_PREFIX = "enc:v1:"

ENRICHMENT_KEY_SPECS: list[tuple[str, str, str, str]] = [
    # (api_field, app_setting_key, settings_attr, group)
    ("serperApiKey", "enrichment_serper_api_key", "serper_api_key", "xray"),
    ("braveSearchApiKey", "enrichment_brave_search_api_key", "brave_search_api_key", "xray"),
    ("serpapiApiKey", "enrichment_serpapi_api_key", "serpapi_api_key", "xray"),
    (
        "millionverifierApiKey",
        "enrichment_millionverifier_api_key",
        "millionverifier_api_key",
        "verifier",
    ),
    ("zerobounceApiKey", "enrichment_zerobounce_api_key", "zerobounce_api_key", "verifier"),
    ("neverbounceApiKey", "enrichment_neverbounce_api_key", "neverbounce_api_key", "verifier"),
    (
        "companiesHouseApiKey",
        "enrichment_companies_house_api_key",
        "companies_house_api_key",
        "registry",
    ),
    (
        "opencorporatesApiKey",
        "enrichment_opencorporates_api_key",
        "opencorporates_api_key",
        "registry",
    ),
    (
        "nzbnApiKey",
        "enrichment_nzbn_api_key",
        "nzbn_api_key",
        "registry",
    ),
    (
        "abrGuid",
        "enrichment_abr_guid",
        "abr_guid",
        "registry",
    ),
]

_BY_API_FIELD = {spec[0]: spec for spec in ENRICHMENT_KEY_SPECS}
_BY_DB_KEY = {spec[1]: spec for spec in ENRICHMENT_KEY_SPECS}


def _read_setting_value(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.startswith(_ENC_PREFIX):
        try:
            return decrypt_secret(cleaned[len(_ENC_PREFIX) :]).strip() or None
        except CredentialCryptoError:
            return None
    # Backward-compatible read for legacy plaintext rows until re-saved.
    return cleaned


def get_enrichment_key(db: Session, api_field: str) -> str | None:
    """Resolve an enrichment API key from AppSetting first, falling back to env."""
    spec = _BY_API_FIELD.get(api_field)
    if spec is None:
        return None
    _, db_key, env_attr, _ = spec
    row = db.get(AppSetting, db_key)
    if row is not None and row.value.strip():
        return _read_setting_value(row.value)
    val = getattr(get_settings(), env_attr, None)
    return val.strip() if isinstance(val, str) and val.strip() else None


def set_enrichment_key(db: Session, api_field: str, value: str | None) -> None:
    spec = _BY_API_FIELD.get(api_field)
    if spec is None:
        raise ValueError(f"Unknown enrichment key: {api_field}")
    _, db_key, _, _ = spec
    cleaned = (value or "").strip()
    row = db.get(AppSetting, db_key)
    if not cleaned:
        if row is not None:
            db.delete(row)
    else:
        stored = f"{_ENC_PREFIX}{encrypt_secret(cleaned)}"
        if row is None:
            db.add(AppSetting(key=db_key, value=stored, updated_at=utc_now()))
        else:
            row.value = stored
            row.updated_at = utc_now()
    db.commit()


def _mask(secret: str | None) -> str | None:
    if not secret:
        return None
    if len(secret) <= 6:
        return "•" * len(secret)
    return f"{secret[:3]}{'•' * 8}{secret[-3:]}"


def get_enrichment_key_status(db: Session) -> dict[str, object]:
    """Return masked enrichment key status (never exposes full secrets)."""
    keys: dict[str, dict[str, object]] = {}
    for api_field, _db_key, _env_attr, group in ENRICHMENT_KEY_SPECS:
        raw = get_enrichment_key(db, api_field)
        keys[api_field] = {
            "configured": bool(raw),
            "masked": _mask(raw),
            "group": group,
        }
    waterfall_keys = get_all_waterfall_provider_keys(db)
    anthropic_key = get_anthropic_api_key(db)
    return {
        "keys": keys,
        "sharedKeys": {
            "anthropicConfigured": bool(anthropic_key),
            "waterfallProvidersConfigured": sorted(waterfall_keys.keys()),
        },
    }
