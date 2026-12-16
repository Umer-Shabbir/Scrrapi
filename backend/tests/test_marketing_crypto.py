"""Unit tests for Marketing credential encryption helpers."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.marketing.crypto import (
    CredentialCryptoError,
    decrypt_json,
    decrypt_secret,
    encrypt_json,
    encrypt_secret,
)


def test_encrypt_decrypt_secret_round_trip_with_explicit_key() -> None:
    key = Fernet.generate_key().decode("utf-8")
    token = encrypt_secret("s3cr3t-app-password", key=key)
    assert token != "s3cr3t-app-password"
    assert decrypt_secret(token, key=key) == "s3cr3t-app-password"


def test_encrypt_decrypt_json_round_trip() -> None:
    key = Fernet.generate_key().decode("utf-8")
    payload = {"smtp_host": "smtp.example.com", "smtp_port": 587, "smtp_password": "pw!"}
    token = encrypt_json(payload, key=key)
    assert decrypt_json(token, key=key) == payload


def test_decrypt_rejects_wrong_key_and_tampered_token() -> None:
    key1 = Fernet.generate_key().decode("utf-8")
    key2 = Fernet.generate_key().decode("utf-8")
    token = encrypt_secret("hello", key=key1)
    with pytest.raises(CredentialCryptoError):
        decrypt_secret(token, key=key2)
    with pytest.raises(CredentialCryptoError):
        decrypt_secret(token[:-4] + "XXXX", key=key1)


def test_fallback_key_derivation_round_trip() -> None:
    token = encrypt_json({"token": "abc"}, key="")
    assert decrypt_json(token, key="") == {"token": "abc"}
