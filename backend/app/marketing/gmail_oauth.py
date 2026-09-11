"""Google OAuth2 helpers for connecting Gmail sender accounts.

Requests `gmail.send` + `gmail.readonly` + `openid email profile` with
`access_type=offline` and `prompt=consent` so refresh tokens are returned for
unattended Celery sending and reply/bounce polling.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from jose import JWTError, jwt

from app.core.config import get_settings

GMAIL_OAUTH_SCOPES = (
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
)

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v2/userinfo"
_OAUTH_STATE_SCOPE = "gmail_oauth_state"


class GmailOAuthError(RuntimeError):
    """Raised when Google OAuth2 is misconfigured or an exchange/refresh fails."""


def google_oauth_configured() -> bool:
    settings = get_settings()
    return bool(settings.google_oauth_client_id and settings.google_oauth_client_secret)


def create_oauth_state(user_id: str, account_label: str | None = None) -> str:
    settings = get_settings()
    expire = datetime.now(UTC) + timedelta(minutes=10)
    payload: dict[str, Any] = {
        "sub": user_id,
        "scope": _OAUTH_STATE_SCOPE,
        "exp": expire,
    }
    if account_label:
        payload["label"] = account_label.strip()[:255]
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_oauth_state(state: str) -> dict[str, str]:
    settings = get_settings()
    try:
        payload = jwt.decode(state, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        raise GmailOAuthError("Invalid or expired OAuth state token") from exc
    if payload.get("scope") != _OAUTH_STATE_SCOPE or not payload.get("sub"):
        raise GmailOAuthError("Invalid OAuth state scope")
    out = {"user_id": str(payload["sub"])}
    if payload.get("label"):
        out["label"] = str(payload["label"])
    return out


def build_auth_url(state: str) -> str:
    settings = get_settings()
    if not google_oauth_configured():
        raise GmailOAuthError(
            "Google OAuth is not configured on the server "
            "(set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET)."
        )
    params = {
        "client_id": settings.google_oauth_client_id,
        "redirect_uri": settings.google_oauth_redirect_uri,
        "response_type": "code",
        "scope": " ".join(GMAIL_OAUTH_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{GOOGLE_AUTH_ENDPOINT}?{urlencode(params)}"


def exchange_code_for_tokens(code: str) -> dict[str, Any]:
    settings = get_settings()
    if not google_oauth_configured():
        raise GmailOAuthError("Google OAuth is not configured on the server")

    try:
        with httpx.Client(timeout=20.0) as client:
            token_resp = client.post(
                GOOGLE_TOKEN_ENDPOINT,
                data={
                    "code": code,
                    "client_id": settings.google_oauth_client_id,
                    "client_secret": settings.google_oauth_client_secret,
                    "redirect_uri": settings.google_oauth_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if token_resp.status_code >= 400:
                raise GmailOAuthError(f"Google token exchange failed: {token_resp.text[:300]}")
            tokens = token_resp.json()
            access_token = tokens.get("access_token")
            if not access_token:
                raise GmailOAuthError("Google token response did not include an access_token")

            userinfo_resp = client.get(
                GOOGLE_USERINFO_ENDPOINT,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if userinfo_resp.status_code >= 400:
                raise GmailOAuthError(
                    f"Google userinfo request failed: {userinfo_resp.text[:300]}"
                )
            userinfo = userinfo_resp.json()
    except httpx.HTTPError as exc:
        raise GmailOAuthError(f"Google OAuth network error: {exc}") from exc
    except ValueError as exc:
        raise GmailOAuthError("Google OAuth returned an invalid JSON response") from exc

    email = userinfo.get("email")
    if not email:
        raise GmailOAuthError("Google account did not return an email address")

    expires_in = int(tokens.get("expires_in", 3600))
    expires_at = (datetime.now(UTC) + timedelta(seconds=expires_in)).isoformat()
    return {
        "email": email,
        "name": userinfo.get("name"),
        "access_token": access_token,
        "refresh_token": tokens.get("refresh_token"),
        "token_expiry": expires_at,
        "scope": tokens.get("scope"),
    }


def refresh_access_token(creds: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    refresh_token = creds.get("refresh_token")
    if not refresh_token:
        raise GmailOAuthError("No refresh_token stored for this Gmail account; please reconnect.")
    if not google_oauth_configured():
        raise GmailOAuthError("Google OAuth client credentials are missing on the server.")

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                GOOGLE_TOKEN_ENDPOINT,
                data={
                    "client_id": settings.google_oauth_client_id,
                    "client_secret": settings.google_oauth_client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
    except httpx.HTTPError as exc:
        raise GmailOAuthError(f"Google token refresh network error: {exc}") from exc
    if resp.status_code >= 400:
        body = (resp.text or "")[:300]
        if "invalid_grant" in body.lower():
            raise GmailOAuthError(
                "Gmail refresh token was revoked or expired (invalid_grant); please reconnect."
            )
        raise GmailOAuthError(f"Google token refresh failed ({resp.status_code}): {body}")
    try:
        tokens = resp.json()
    except ValueError as exc:
        raise GmailOAuthError("Google token refresh returned invalid JSON") from exc

    access_token = tokens.get("access_token")
    if not access_token:
        raise GmailOAuthError("Google refresh response did not include an access_token")

    expires_in = int(tokens.get("expires_in", 3600))
    updated = dict(creds)
    updated["access_token"] = access_token
    updated["token_expiry"] = (datetime.now(UTC) + timedelta(seconds=expires_in)).isoformat()
    if tokens.get("refresh_token"):
        updated["refresh_token"] = tokens["refresh_token"]
    return updated


def ensure_valid_gmail_creds(creds: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Refresh the access token if missing or expiring within 60 seconds."""
    expiry_raw = creds.get("token_expiry")
    if not creds.get("access_token"):
        return refresh_access_token(creds), True
    if not expiry_raw:
        return creds, False
    try:
        expiry = datetime.fromisoformat(str(expiry_raw).replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
    except ValueError:
        return refresh_access_token(creds), True

    if datetime.now(UTC) + timedelta(seconds=60) >= expiry:
        return refresh_access_token(creds), True
    return creds, False
