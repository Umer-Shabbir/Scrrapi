"""Social account session management API router (Facebook, Instagram, LinkedIn).

Mounted under `/api/marketing`:
- GET    /social-accounts                        -> list accounts + capabilities
- POST   /social-accounts/import                 -> connect via Playwright storageState / cookies
- POST   /social-accounts/interactive-login      -> launch local visible Chromium login window
- PATCH  /social-accounts/{id}                   -> edit label, limits, status
- POST   /social-accounts/{id}/reauth            -> replace session cookies (import or interactive)
- POST   /social-accounts/{id}/verify            -> verify session is still logged in
- DELETE /social-accounts/{id}                   -> remove social account
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_app_db, require_owner
from app.core.config import get_settings
from app.db.models.marketing import (
    SOCIAL_ACCOUNT_PLATFORMS,
    SocialAccount,
)
from app.db.models.user import User
from app.marketing.crypto import CredentialCryptoError, decrypt_json, encrypt_json
from app.marketing.social_accounts import (
    SocialSessionError,
    capture_interactive_login,
    interactive_login_available,
    normalize_session_payload,
    verify_social_session,
)
from app.marketing.time_utils import utc_now

router = APIRouter()


class SocialAccountImportRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    platform: str
    label: str = Field(min_length=1, max_length=255)
    session_json: str | dict[str, Any] | list[Any] = Field(alias="sessionJson")
    account_handle: str | None = Field(default=None, max_length=255, alias="accountHandle")
    daily_scrape_limit: int = Field(default=25, ge=1, le=200, alias="dailyScrapeLimit")
    min_interval_s: int = Field(default=90, ge=30, le=3600, alias="minIntervalS")
    verify_on_save: bool = Field(default=False, alias="verifyOnSave")


class SocialAccountInteractiveLoginRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    platform: str
    label: str = Field(min_length=1, max_length=255)
    daily_scrape_limit: int = Field(default=25, ge=1, le=200, alias="dailyScrapeLimit")
    min_interval_s: int = Field(default=90, ge=30, le=3600, alias="minIntervalS")


class SocialAccountUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    label: str | None = Field(default=None, min_length=1, max_length=255)
    account_handle: str | None = Field(default=None, max_length=255, alias="accountHandle")
    status: str | None = None
    daily_scrape_limit: int | None = Field(default=None, ge=1, le=200, alias="dailyScrapeLimit")
    min_interval_s: int | None = Field(default=None, ge=30, le=3600, alias="minIntervalS")


class SocialAccountReauthRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: str = Field(default="import")  # import | interactive
    session_json: str | dict[str, Any] | list[Any] | None = Field(default=None, alias="sessionJson")
    verify_on_save: bool = Field(default=False, alias="verifyOnSave")


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid social account id",
        ) from exc


def _get_owned_social_account(db: Session, account_id: str, user: User) -> SocialAccount:
    aid = _parse_uuid(account_id)
    acc = db.execute(
        select(SocialAccount).where(SocialAccount.id == aid, SocialAccount.owner_id == user.id)
    ).scalar_one_or_none()
    if acc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Social account not found"
        )
    return acc


def _social_account_dict(account: SocialAccount) -> dict[str, Any]:
    now = utc_now()
    today = now.date()
    used_today = account.scraped_today_count if account.scraped_today_date == today else 0
    return {
        "id": str(account.id),
        "platform": account.platform,
        "label": account.label,
        "accountHandle": account.account_handle,
        "profileUrl": account.profile_url,
        "status": account.status,
        "dailyScrapeLimit": account.daily_scrape_limit,
        "minIntervalS": account.min_interval_s,
        "scrapedTodayCount": used_today,
        "cooldownUntil": account.cooldown_until.isoformat() if account.cooldown_until else None,
        "lastScrapedAt": account.last_scraped_at.isoformat() if account.last_scraped_at else None,
        "lastVerifiedAt": (
            account.last_verified_at.isoformat() if account.last_verified_at else None
        ),
        "lastError": account.last_error,
        "createdAt": account.created_at.isoformat(),
        "updatedAt": account.updated_at.isoformat(),
    }


def _validate_platform(raw: str) -> str:
    plat = (raw or "").strip().lower()
    if plat not in SOCIAL_ACCOUNT_PLATFORMS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported platform '{raw}' (expected facebook, instagram, or linkedin)",
        )
    return plat


@router.get("/social-accounts")
def list_social_accounts(
    platform: str | None = Query(default=None),
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict[str, Any]:
    stmt = select(SocialAccount).where(SocialAccount.owner_id == user.id)
    if platform:
        stmt = stmt.where(SocialAccount.platform == _validate_platform(platform))
    rows = db.execute(stmt.order_by(SocialAccount.created_at.desc())).scalars().all()
    settings = get_settings()
    return {
        "items": [_social_account_dict(r) for r in rows],
        "interactiveLoginAvailable": interactive_login_available(),
        "defaults": {
            "dailyScrapeLimit": settings.social_default_daily_limit,
            "minIntervalS": settings.social_default_min_interval_s,
        },
    }


@router.post("/social-accounts/import", status_code=status.HTTP_201_CREATED)
def import_social_account(
    payload: SocialAccountImportRequest,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict[str, Any]:
    plat = _validate_platform(payload.platform)
    try:
        storage_state = normalize_session_payload(plat, payload.session_json)
    except SocialSessionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    now = utc_now()
    acc_status = "connected"
    handle = (payload.account_handle or "").strip() or None
    last_verified_at = None
    last_error = None

    if payload.verify_on_save:
        check = verify_social_session(plat, storage_state)
        last_verified_at = now
        if check["ok"]:
            acc_status = "connected"
            if check.get("handle") and not handle:
                handle = str(check["handle"])[:255]
        else:
            acc_status = str(check.get("status") or "error")
            last_error = check.get("error")

    account = SocialAccount(
        owner_id=user.id,
        platform=plat,
        label=payload.label.strip(),
        account_handle=handle,
        status=acc_status,
        session_encrypted=encrypt_json(storage_state),
        daily_scrape_limit=payload.daily_scrape_limit,
        min_interval_s=payload.min_interval_s,
        last_verified_at=last_verified_at,
        last_error=last_error,
        created_at=now,
        updated_at=now,
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return _social_account_dict(account)


@router.post("/social-accounts/interactive-login", status_code=status.HTTP_201_CREATED)
def interactive_login_social_account(
    payload: SocialAccountInteractiveLoginRequest,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict[str, Any]:
    plat = _validate_platform(payload.platform)
    if not interactive_login_available():
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=(
                "Interactive browser login is unavailable on this headless/Docker server. "
                "Import exported browser cookies or Playwright storageState JSON instead."
            ),
        )
    try:
        storage_state = capture_interactive_login(plat)
    except SocialSessionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to capture login session: {str(exc)[:240]}",
        ) from exc

    now = utc_now()
    account = SocialAccount(
        owner_id=user.id,
        platform=plat,
        label=payload.label.strip(),
        status="connected",
        session_encrypted=encrypt_json(storage_state),
        daily_scrape_limit=payload.daily_scrape_limit,
        min_interval_s=payload.min_interval_s,
        last_verified_at=now,
        created_at=now,
        updated_at=now,
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return _social_account_dict(account)


@router.patch("/social-accounts/{account_id}")
def update_social_account(
    account_id: str,
    payload: SocialAccountUpdateRequest,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict[str, Any]:
    account = _get_owned_social_account(db, account_id, user)
    if payload.label is not None:
        account.label = payload.label.strip()
    if payload.account_handle is not None:
        account.account_handle = payload.account_handle.strip() or None
    if payload.daily_scrape_limit is not None:
        account.daily_scrape_limit = payload.daily_scrape_limit
    if payload.min_interval_s is not None:
        account.min_interval_s = payload.min_interval_s
    if payload.status is not None:
        if payload.status not in {"connected", "disabled"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Status can only be toggled between 'connected' and 'disabled'",
            )
        account.status = payload.status
        if payload.status == "connected":
            account.last_error = None
            account.cooldown_until = None
    account.updated_at = utc_now()
    db.commit()
    db.refresh(account)
    return _social_account_dict(account)


@router.post("/social-accounts/{account_id}/reauth")
def reauth_social_account(
    account_id: str,
    payload: SocialAccountReauthRequest,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict[str, Any]:
    account = _get_owned_social_account(db, account_id, user)
    mode = (payload.mode or "import").strip().lower()
    if mode == "interactive":
        if not interactive_login_available():
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail="Interactive browser login is unavailable on this headless/Docker server.",
            )
        try:
            storage_state = capture_interactive_login(account.platform)
        except SocialSessionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    elif mode == "import":
        if payload.session_json is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="sessionJson is required for import mode",
            )
        try:
            storage_state = normalize_session_payload(account.platform, payload.session_json)
        except SocialSessionError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="mode must be 'import' or 'interactive'",
        )

    now = utc_now()
    account.session_encrypted = encrypt_json(storage_state)
    account.status = "connected"
    account.cooldown_until = None
    account.last_error = None
    account.updated_at = now
    if payload.verify_on_save:
        check = verify_social_session(account.platform, storage_state)
        account.last_verified_at = now
        if check["ok"]:
            if check.get("handle"):
                account.account_handle = str(check["handle"])[:255]
        else:
            account.status = str(check.get("status") or "error")
            account.last_error = check.get("error")

    db.commit()
    db.refresh(account)
    return _social_account_dict(account)


@router.post("/social-accounts/{account_id}/verify")
def verify_social_account_endpoint(
    account_id: str,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict[str, Any]:
    account = _get_owned_social_account(db, account_id, user)
    try:
        storage_state = decrypt_json(account.session_encrypted)
    except CredentialCryptoError as exc:
        account.status = "error"
        account.last_error = "Could not decrypt stored session; please re-login."
        account.updated_at = utc_now()
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=account.last_error
        ) from exc

    check = verify_social_session(account.platform, storage_state)
    now = utc_now()
    account.last_verified_at = now
    account.updated_at = now
    if check["ok"]:
        account.status = "connected"
        account.last_error = None
        account.cooldown_until = None
        if check.get("handle"):
            account.account_handle = str(check["handle"])[:255]
    else:
        account.status = str(check.get("status") or "error")
        account.last_error = check.get("error")
    db.commit()
    db.refresh(account)
    return {
        "ok": bool(check["ok"]),
        "error": check.get("error"),
        "account": _social_account_dict(account),
    }


@router.delete("/social-accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_social_account(
    account_id: str,
    user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> None:
    account = _get_owned_social_account(db, account_id, user)
    db.delete(account)
    db.commit()
