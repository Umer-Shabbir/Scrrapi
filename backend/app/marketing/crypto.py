"""Fernet encryption helpers for email account credentials and OAuth tokens.

Uses `MARKETING_ENCRYPTION_KEY` when configured. When unset (typical in local
development), derives a deterministic Fernet key from `jwt_secret` via SHA-256
and logs a one-time warning so rotating `jwt_secret` doesn't surprise operators
in production.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

logger = logging.getLogger(__name__)
_warned_fallback = False


class CredentialCryptoError(ValueError):
    """Raised when stored credentials cannot be decrypted or decoded."""


def _build_fernet(raw_key: str | None = None) -> Fernet:
    global _warned_fallback
    settings = get_settings()
    key = raw_key if raw_key is not None else settings.marketing_encryption_key
    if key and key.strip():
        return Fernet(key.strip().encode("utf-8"))

    if not _warned_fallback:
        logger.warning(
            "MARKETING_ENCRYPTION_KEY is unset; deriving email credential key from JWT_SECRET. "
            "Set MARKETING_ENCRYPTION_KEY in production to decouple rotation."
        )
        _warned_fallback = True

    digest = hashlib.sha256(f"marketing:{settings.jwt_secret}".encode()).digest()
    derived = base64.urlsafe_b64encode(digest)
    return Fernet(derived)


def encrypt_secret(value: str, key: str | None = None) -> str:
    fernet = _build_fernet(key)
    return fernet.encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str, key: str | None = None) -> str:
    fernet = _build_fernet(key)
    try:
        return fernet.decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise CredentialCryptoError("Could not decrypt stored email credentials") from exc


def encrypt_json(data: dict[str, Any], key: str | None = None) -> str:
    return encrypt_secret(json.dumps(data, separators=(",", ":")), key=key)


def decrypt_json(token: str, key: str | None = None) -> dict[str, Any]:
    raw = decrypt_secret(token, key=key)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CredentialCryptoError("Decrypted credentials payload is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise CredentialCryptoError("Decrypted credentials payload must be a JSON object")
    return parsed
