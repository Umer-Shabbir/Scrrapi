"""Session storage, rate limiting, and login verification for social accounts.

Supports Facebook, Instagram, and LinkedIn via encrypted Playwright
`storage_state` payloads (cookies + origins). Passwords are never requested or
stored. When running on a local desktop with a GUI display, users may launch a
visible Chromium window to sign in manually; on headless/Docker deployments,
users import exported session JSON cookies instead.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models.marketing import SOCIAL_ACCOUNT_PLATFORMS, SocialAccount
from app.marketing.alerts import send_marketing_alert
from app.marketing.time_utils import utc_now

logger = logging.getLogger(__name__)

MAX_SESSION_PAYLOAD_BYTES = 512 * 1024  # 512 KiB
MAX_SESSION_COOKIES = 200
MAX_SESSION_ORIGINS = 50

PLATFORM_META: dict[str, dict[str, Any]] = {
    "facebook": {
        "label": "Facebook",
        "domains": ("facebook.com", "fb.com"),
        "login_url": "https://www.facebook.com/login/",
        "verify_url": "https://www.facebook.com/",
        "auth_cookies": ("c_user", "xs"),
        "login_paths": ("/login", "/checkpoint", "/recover", "/two_step_verification"),
    },
    "instagram": {
        "label": "Instagram",
        "domains": ("instagram.com",),
        "login_url": "https://www.instagram.com/accounts/login/",
        "verify_url": "https://www.instagram.com/",
        "auth_cookies": ("sessionid",),
        "login_paths": ("/accounts/login", "/challenge", "/accounts/suspended"),
    },
    "linkedin": {
        "label": "LinkedIn",
        "domains": ("linkedin.com",),
        "login_url": "https://www.linkedin.com/login",
        "verify_url": "https://www.linkedin.com/feed/",
        "auth_cookies": ("li_at",),
        "login_paths": ("/login", "/uas/login", "/checkpoint", "/authwall"),
    },
}


class SocialSessionError(ValueError):
    """Raised when a social account session payload is invalid or login fails."""


def interactive_login_available() -> bool:
    """Return True when the backend host can plausibly open a visible browser window."""
    settings = get_settings()
    if not settings.social_interactive_login_enabled:
        return False
    if os.environ.get("DOCKER_CONTAINER") or os.path.exists("/.dockerenv"):
        return False
    if sys.platform == "win32" or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _domain_matches(cookie_domain: str, allowed_domains: tuple[str, ...]) -> bool:
    dom = (cookie_domain or "").strip().lower().lstrip(".")
    if not dom:
        return False
    return any(dom == a or dom.endswith(f".{a}") for a in allowed_domains)


def _normalize_same_site(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in {"strict"}:
        return "Strict"
    if val in {"none", "no_restriction"}:
        return "None"
    return "Lax"


def _normalize_cookie(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()
    value = raw.get("value")
    domain = str(raw.get("domain") or "").strip()
    if not name or value is None or not domain:
        return None
    cookie: dict[str, Any] = {
        "name": name,
        "value": str(value),
        "domain": domain,
        "path": str(raw.get("path") or "/"),
        "httpOnly": bool(raw.get("httpOnly", False)),
        "secure": bool(raw.get("secure", True)),
        "sameSite": _normalize_same_site(raw.get("sameSite")),
    }
    expires_raw = raw.get("expires")
    if expires_raw is None:
        expires_raw = raw.get("expirationDate")
    if expires_raw is not None:
        try:
            exp = float(expires_raw)
            if exp > 0:
                cookie["expires"] = exp
        except (TypeError, ValueError):
            pass
    return cookie


def normalize_session_payload(platform: str, raw_payload: Any) -> dict[str, Any]:
    """Validate and normalize a Playwright `storage_state` dict or bare cookie array."""
    plat = (platform or "").strip().lower()
    if plat not in SOCIAL_ACCOUNT_PLATFORMS:
        raise SocialSessionError(f"Unsupported social platform '{platform}'")
    meta = PLATFORM_META[plat]

    if isinstance(raw_payload, str):
        text = raw_payload.strip()
        if not text:
            raise SocialSessionError("Session JSON cannot be empty")
        if len(text.encode("utf-8")) > MAX_SESSION_PAYLOAD_BYTES:
            raise SocialSessionError(
                f"Session JSON exceeds maximum size ({MAX_SESSION_PAYLOAD_BYTES // 1024} KiB)"
            )
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SocialSessionError(f"Invalid session JSON: {exc.msg}") from exc
    else:
        parsed = raw_payload
        try:
            encoded_len = len(json.dumps(parsed).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise SocialSessionError(f"Invalid session payload: {exc}") from exc
        if encoded_len > MAX_SESSION_PAYLOAD_BYTES:
            raise SocialSessionError(
                f"Session JSON exceeds maximum size ({MAX_SESSION_PAYLOAD_BYTES // 1024} KiB)"
            )

    origins: list[dict[str, Any]] = []
    raw_cookies: Any
    if isinstance(parsed, list):
        raw_cookies = parsed
    elif isinstance(parsed, dict):
        raw_cookies = parsed.get("cookies")
        if not isinstance(raw_cookies, list):
            raise SocialSessionError(
                "Session JSON must be a Playwright storageState object with a 'cookies' array "
                "or a bare JSON array of cookies."
            )
        raw_origins = parsed.get("origins")
        if isinstance(raw_origins, list):
            if len(raw_origins) > MAX_SESSION_ORIGINS:
                raise SocialSessionError(
                    f"Too many origins in session JSON (max {MAX_SESSION_ORIGINS})"
                )
            origins = [o for o in raw_origins if isinstance(o, dict) and o.get("origin")]
    else:
        raise SocialSessionError("Session JSON must be an object or cookie array.")

    if len(raw_cookies) > MAX_SESSION_COOKIES:
        raise SocialSessionError(
            f"Too many cookies in session JSON (max {MAX_SESSION_COOKIES})"
        )

    cookies: list[dict[str, Any]] = []
    for item in raw_cookies:
        norm = _normalize_cookie(item)
        if norm is not None:
            cookies.append(norm)

    platform_cookies = [c for c in cookies if _domain_matches(c["domain"], meta["domains"])]
    if not platform_cookies:
        doms = " / ".join(meta["domains"])
        raise SocialSessionError(
            f"No cookies found for {meta['label']} ({doms}). "
            "Export cookies while logged into that platform."
        )

    return {"cookies": cookies, "origins": origins}


def has_auth_cookie(platform: str, storage_state: dict[str, Any]) -> bool:
    meta = PLATFORM_META.get(platform)
    if not meta:
        return False
    names = {
        str(c.get("name") or "")
        for c in (storage_state.get("cookies") or [])
        if isinstance(c, dict) and _domain_matches(str(c.get("domain") or ""), meta["domains"])
    }
    return any(req in names for req in meta["auth_cookies"])


def can_social_account_scrape(
    account: SocialAccount, now_utc: datetime
) -> tuple[bool, datetime | None]:
    """Return `(allowed, retry_at)` enforcing status, cooldown, daily cap, and interval."""
    if account.status != "connected":
        return False, None

    if account.cooldown_until and account.cooldown_until > now_utc:
        return False, account.cooldown_until

    today = now_utc.date()
    used_today = account.scraped_today_count if account.scraped_today_date == today else 0
    limit = max(1, int(account.daily_scrape_limit or 25))
    if used_today >= limit:
        tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time())
        return False, tomorrow

    min_gap = max(0, int(account.min_interval_s or 0))
    if min_gap > 0 and account.last_scraped_at:
        next_allowed = account.last_scraped_at + timedelta(seconds=min_gap)
        if next_allowed > now_utc:
            return False, next_allowed

    return True, None


def record_social_scrape_usage(account: SocialAccount, now_utc: datetime) -> None:
    today = now_utc.date()
    if account.scraped_today_date != today:
        account.scraped_today_date = today
        account.scraped_today_count = 0
    account.scraped_today_count = int(account.scraped_today_count or 0) + 1
    account.last_scraped_at = now_utc
    account.updated_at = now_utc


def try_claim_social_scrape_slot(
    db: Session, account_id: Any, now_utc: datetime | None = None
) -> tuple[bool, datetime | None, SocialAccount | None]:
    """Atomically check rate limits and reserve a scrape slot using SELECT ... FOR UPDATE."""
    now = now_utc or utc_now()
    account = db.execute(
        select(SocialAccount).where(SocialAccount.id == account_id).with_for_update()
    ).scalar_one_or_none()
    if account is None:
        return False, None, None
    allowed, retry_at = can_social_account_scrape(account, now)
    if not allowed:
        return False, retry_at, account
    record_social_scrape_usage(account, now)
    db.flush()
    return True, None, account


def mark_social_account_issue(
    db: Session,
    account: SocialAccount,
    *,
    status: str,
    error: str,
    cooldown_minutes: int = 0,
    now_utc: datetime | None = None,
) -> None:
    """Update account health status, optional cooldown, and emit a marketing alert."""
    now = now_utc or utc_now()
    account.status = status
    account.last_error = (error or "")[:1000]
    account.updated_at = now
    if cooldown_minutes > 0:
        account.cooldown_until = now + timedelta(minutes=cooldown_minutes)
    try:
        plat_label = PLATFORM_META.get(account.platform, {}).get("label", account.platform)
        send_marketing_alert(
            db,
            event="account_error",
            title=f"{plat_label} account needs attention: {account.label}",
            details={
                "accountId": str(account.id),
                "platform": account.platform,
                "status": status,
                "reason": (error or "")[:240],
            },
        )
    except Exception:  # noqa: BLE001 -- alerting must never break node execution
        logger.debug("Failed to dispatch social account alert", exc_info=True)


def _detect_wall_in_url(
    platform: str, url: str, title: str = "", body_text: str = ""
) -> str | None:
    """Return `'needs_reauth'`, `'rate_limited'`, or `None` for a verification response."""
    meta = PLATFORM_META.get(platform)
    if not meta:
        return None
    low_url = (url or "").lower()
    low_title = (title or "").lower()
    low_body = (body_text or "")[:3000].lower()

    for path in meta["login_paths"]:
        if path in low_url:
            return "needs_reauth"

    if any(
        tok in low_title
        for tok in ("log in", "login", "sign in", "security verification", "checkpoint")
    ):
        return "needs_reauth"

    if any(
        tok in low_body
        for tok in (
            "unusual activity",
            "verify your identity",
            "confirm your identity",
            "we noticed suspicious",
            "temporarily locked",
        )
    ):
        return "needs_reauth"

    if any(
        tok in low_body
        for tok in (
            "too many requests",
            "please wait a few minutes before you try again",
            "rate limit",
            "try again later",
        )
    ):
        return "rate_limited"

    return None


def _run_async(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def _verify_social_session_async(
    platform: str, storage_state: dict[str, Any], timeout_ms: int
) -> dict[str, Any]:
    from playwright.async_api import async_playwright

    meta = PLATFORM_META[platform]
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(storage_state=storage_state)  # type: ignore[arg-type]
            page = await context.new_page()
            resp = await page.goto(
                meta["verify_url"],
                wait_until="domcontentloaded",
                timeout=timeout_ms,
            )
            if resp is not None and resp.status == 429:
                return {
                    "ok": False,
                    "status": "rate_limited",
                    "handle": None,
                    "error": f"{meta['label']} returned HTTP 429 (rate limited).",
                }
            # Brief settle for client-side redirects to /login or /authwall
            try:
                await page.wait_for_timeout(1500)
            except Exception:  # noqa: BLE001
                pass
            cur_url = page.url or ""
            title = ""
            body_text = ""
            try:
                title = await page.title()
            except Exception:  # noqa: BLE001
                pass
            try:
                body_text = await page.inner_text("body")
            except Exception:  # noqa: BLE001
                pass

            issue = _detect_wall_in_url(platform, cur_url, title, body_text)
            if issue == "needs_reauth":
                return {
                    "ok": False,
                    "status": "needs_reauth",
                    "handle": None,
                    "error": f"{meta['label']} redirected to login/verification ({cur_url[:120]}).",
                }
            if issue == "rate_limited":
                return {
                    "ok": False,
                    "status": "rate_limited",
                    "handle": None,
                    "error": f"{meta['label']} is rate-limiting this session.",
                }
            if not has_auth_cookie(platform, dict(await context.storage_state())):
                return {
                    "ok": False,
                    "status": "needs_reauth",
                    "handle": None,
                    "error": f"Required {meta['label']} session cookie is missing or expired.",
                }

            handle: str | None = None
            try:
                if platform == "linkedin":
                    el = await page.query_selector(
                        "div.feed-identity-module__actor-meta a, .t-16.t-black.t-bold"
                    )
                    if el:
                        handle = (await el.inner_text()).strip()[:255] or None
                elif platform == "instagram":
                    el = await page.query_selector('a[href^="/"][role="link"] span')
                    if el:
                        txt = (await el.inner_text()).strip()
                        if txt and "home" not in txt.lower() and len(txt) < 60:
                            handle = txt
            except Exception:  # noqa: BLE001
                pass

            return {"ok": True, "status": "connected", "handle": handle, "error": None}
        finally:
            await browser.close()


def verify_social_session(
    platform: str, storage_state: dict[str, Any], *, timeout_ms: int | None = None
) -> dict[str, Any]:
    """Check whether a saved `storage_state` is still authenticated without bypassing checks."""
    plat = (platform or "").strip().lower()
    if plat not in SOCIAL_ACCOUNT_PLATFORMS:
        return {
            "ok": False,
            "status": "error",
            "handle": None,
            "error": f"Unsupported social platform '{platform}'",
        }
    t_ms = timeout_ms or get_settings().social_scrape_timeout_ms
    try:
        return _run_async(_verify_social_session_async(plat, storage_state, t_ms))
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "error",
            "handle": None,
            "error": f"Session check failed: {str(exc)[:240]}",
        }


async def _capture_interactive_login_async(platform: str, timeout_s: int) -> dict[str, Any]:
    from playwright.async_api import async_playwright

    meta = PLATFORM_META[platform]
    deadline = time.monotonic() + max(30, timeout_s)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        try:
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(meta["login_url"], wait_until="domcontentloaded", timeout=30_000)

            while time.monotonic() < deadline:
                if page.is_closed():
                    raise SocialSessionError("Browser window was closed before login completed.")
                state = dict(await context.storage_state())
                cur_url = (page.url or "").lower()
                on_login_page = any(lp in cur_url for lp in meta["login_paths"])
                if has_auth_cookie(platform, state) and not on_login_page:
                    # Wait briefly so post-login cookies finish persisting
                    await asyncio.sleep(2.0)
                    return dict(await context.storage_state())
                await asyncio.sleep(1.5)

            raise SocialSessionError(
                f"Timed out waiting for manual {meta['label']} login ({timeout_s}s)."
            )
        finally:
            await browser.close()


def capture_interactive_login(platform: str, *, timeout_s: int | None = None) -> dict[str, Any]:
    """Launch a visible Chromium window so the user can manually log into a social platform."""
    plat = (platform or "").strip().lower()
    if plat not in SOCIAL_ACCOUNT_PLATFORMS:
        raise SocialSessionError(f"Unsupported social platform '{platform}'")
    if not interactive_login_available():
        raise SocialSessionError(
            "Interactive browser login is unavailable on this headless/Docker server. "
            "Use 'Import Session / Cookies JSON' instead."
        )
    t_s = timeout_s or get_settings().social_login_timeout_s
    return _run_async(_capture_interactive_login_async(plat, t_s))
