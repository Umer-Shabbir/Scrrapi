"""Authenticated Playwright profile scrapers for Facebook, Instagram, and LinkedIn.

Used strictly for low-volume, rate-limited enrichment of top-tier leads inside
Automation Flows (`facebook_scraper`, `instagram_scraper`, `linkedin_scraper`).

Safety invariants:
- No stealth/fingerprint spoofing and no CAPTCHA/challenge bypassing.
- Any login redirect, checkpoint, verification wall, or HTTP 429 immediately
  halts the scrape, marks the SocialAccount as `needs_reauth` or `rate_limited`,
  and emits an alert so the user can re-authenticate manually.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models.marketing import (
    Automation,
    AutomationEnrollment,
    SocialAccount,
)
from app.db.models.result import (
    EMAIL_COLUMN_CHARS,
    PHONE_COLUMN_CHARS,
    Result,
)
from app.marketing.crypto import CredentialCryptoError, decrypt_json
from app.marketing.social_accounts import (
    PLATFORM_META,
    _detect_wall_in_url,
    _run_async,
    mark_social_account_issue,
    try_claim_social_scrape_slot,
)
from app.marketing.time_utils import utc_now

logger = logging.getLogger(__name__)

SOCIAL_SCRAPER_NODE_TYPES = frozenset(
    {"facebook_scraper", "instagram_scraper", "linkedin_scraper"}
)

NODE_TYPE_TO_PLATFORM: dict[str, str] = {
    "facebook_scraper": "facebook",
    "instagram_scraper": "instagram",
    "linkedin_scraper": "linkedin",
}

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
_COMPACT_NUM_RE = re.compile(
    r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*([kKmMbB])?"
)
_JUNK_VALUES = frozenset({"n/a", "na", "none", "null", "-", "unknown"})


@dataclass(slots=True)
class SocialScrapeResult:
    status: str  # enriched | skipped | needs_reauth | rate_limited | failed
    platform: str
    url: str
    data: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    error: str | None = None
    account_issue: str | None = None  # needs_reauth | rate_limited | None


def validate_social_url(raw: str | None, platform: str) -> str | None:
    """Return the first valid `http(s)` URL matching `platform` from a field value."""
    meta = PLATFORM_META.get(platform)
    if not raw or not meta:
        return None
    for part in str(raw).split(","):
        cleaned = part.strip()
        if not cleaned or cleaned.lower() in _JUNK_VALUES:
            continue
        low = cleaned.lower()
        if low.startswith(("javascript:", "mailto:", "tel:", "data:")):
            continue
        if not low.startswith(("http://", "https://")):
            if "." not in cleaned or " " in cleaned:
                continue
            cleaned = f"https://{cleaned}"
        try:
            parsed = urlsplit(cleaned)
        except ValueError:
            continue
        host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
        if parsed.scheme not in {"http", "https"} or not host:
            continue
        if any(host == d or host.endswith(f".{d}") for d in meta["domains"]):
            return cleaned[:500]
    return None


def parse_compact_count(raw: str | None) -> int | None:
    """Parse human-readable counts like `'1.2K'`, `'3,450'`, `'2.1M'` into an int."""
    if not raw:
        return None
    match = _COMPACT_NUM_RE.search(str(raw))
    if not match:
        return None
    num_str = match.group(1).replace(",", "")
    suffix = (match.group(2) or "").lower()
    try:
        value = float(num_str)
    except ValueError:
        return None
    if suffix == "k":
        value *= 1_000
    elif suffix == "m":
        value *= 1_000_000
    elif suffix == "b":
        value *= 1_000_000_000
    return int(round(value))


def extract_contact_hints(text: str | None) -> tuple[list[str], list[str]]:
    """Extract candidate emails and phone numbers from bio / about text."""
    if not text:
        return [], []
    emails: list[str] = []
    seen_e: set[str] = set()
    for match in _EMAIL_RE.findall(text):
        cleaned = match.strip().rstrip(".,;:")
        low = cleaned.lower()
        if low not in seen_e and not low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
            seen_e.add(low)
            emails.append(cleaned)

    phones: list[str] = []
    seen_p: set[str] = set()
    for match in _PHONE_RE.findall(text):
        digits = re.sub(r"\D", "", match)
        if 8 <= len(digits) <= 15 and digits not in seen_p:
            seen_p.add(digits)
            phones.append(match.strip())
    return emails[:5], phones[:5]


def _meta_content(soup: BeautifulSoup, prop: str) -> str | None:
    tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    if tag and tag.get("content"):
        return str(tag["content"]).strip() or None
    return None


def _clean_text(val: str | None, max_len: int = 500) -> str | None:
    if not val:
        return None
    cleaned = re.sub(r"\s+", " ", str(val)).strip()
    return cleaned[:max_len] or None


def _extract_external_url(soup: BeautifulSoup, platform: str) -> str | None:
    domains = PLATFORM_META[platform]["domains"]
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href.startswith(("http://", "https://")):
            continue
        try:
            host = (urlsplit(href).hostname or "").lower().removeprefix("www.")
        except ValueError:
            continue
        if not host:
            continue
        if any(host == d or host.endswith(f".{d}") for d in domains):
            continue
        if any(
            skip in host
            for skip in (
                "l.facebook.com",
                "l.instagram.com",
                "meta.com",
                "fbcdn.net",
                "cdninstagram",
            )
        ):
            continue
        return href[:500]
    return None


def parse_facebook_html(
    url: str, html_text: str, *, extract_posts: bool = False
) -> dict[str, Any]:
    soup = BeautifulSoup(html_text or "", "html.parser")
    text = soup.get_text(" ", strip=True)
    og_title = _meta_content(soup, "og:title")
    og_desc = _meta_content(soup, "og:description") or _meta_content(soup, "description")

    name = None
    h1 = soup.find("h1")
    if h1:
        name = _clean_text(h1.get_text(" ", strip=True), 200)
    if not name and og_title:
        name = _clean_text(re.sub(r"\s*\|\s*Facebook\s*$", "", og_title, flags=re.I), 200)

    followers = None
    likes = None
    m_foll = re.search(r"([\d.,]+\s*[kKmMbB]?)\s+followers?", text, re.I)
    if m_foll:
        followers = parse_compact_count(m_foll.group(1))
    m_like = re.search(r"([\d.,]+\s*[kKmMbB]?)\s+likes?", text, re.I)
    if m_like:
        likes = parse_compact_count(m_like.group(1))

    category = None
    m_cat = re.search(r"Page\s*[·•]\s*([A-Za-z][A-Za-z &/'-]{1,59})", text)
    if m_cat:
        category = _clean_text(m_cat.group(1), 100)

    bio = _clean_text(og_desc, 500)
    emails, phones = extract_contact_hints(f"{bio or ''} {text[:4000]}")
    website = _extract_external_url(soup, "facebook")

    data: dict[str, Any] = {
        "url": url,
        "name": name,
        "category": category,
        "bio": bio,
        "followers": followers,
        "likes": likes,
        "email": emails[0] if emails else None,
        "phone": phones[0] if phones else None,
        "website": website,
        "scrapedAt": utc_now().isoformat(),
    }
    if extract_posts:
        time_el = soup.find("time") or soup.find("abbr")
        if time_el:
            raw_time = (
                time_el.get("datetime")
                or time_el.get("title")
                or time_el.get_text(" ", strip=True)
            )
            time_str = " ".join(raw_time) if isinstance(raw_time, list) else str(raw_time)
            data["latestPostDate"] = _clean_text(time_str, 80)
    return {k: v for k, v in data.items() if v is not None}


def parse_instagram_html(
    url: str, html_text: str, *, extract_posts: bool = False
) -> dict[str, Any]:
    soup = BeautifulSoup(html_text or "", "html.parser")
    text = soup.get_text(" ", strip=True)
    og_title = _meta_content(soup, "og:title")
    og_desc = _meta_content(soup, "og:description") or _meta_content(soup, "description")

    handle = None
    path_seg = urlsplit(url).path.strip("/").split("/")[0]
    if path_seg and path_seg.lower() not in {"p", "reel", "reels", "stories", "explore"}:
        handle = f"@{path_seg}"

    full_name = None
    if og_title:
        m_name = re.match(r"^(.*?)\s*\(@([^)]+)\)", og_title)
        if m_name:
            full_name = _clean_text(m_name.group(1), 160)
            handle = f"@{m_name.group(2).strip()}"
        else:
            stripped_title = re.sub(r"\s*[•·|]\s*Instagram.*$", "", og_title, flags=re.I)
            full_name = _clean_text(stripped_title, 160)

    followers = None
    following = None
    posts_count = None
    stats_src = f"{og_desc or ''} {text[:3000]}"
    m_f = re.search(r"([\d.,]+\s*[kKmMbB]?)\s+followers?", stats_src, re.I)
    if m_f:
        followers = parse_compact_count(m_f.group(1))
    m_fg = re.search(r"([\d.,]+\s*[kKmMbB]?)\s+following", stats_src, re.I)
    if m_fg:
        following = parse_compact_count(m_fg.group(1))
    m_p = re.search(r"([\d.,]+\s*[kKmMbB]?)\s+posts?", stats_src, re.I)
    if m_p:
        posts_count = parse_compact_count(m_p.group(1))

    bio = None
    if og_desc:
        # Instagram meta description often ends with `on Instagram: "<bio>"`
        m_bio = re.search(r'on Instagram:\s*["“](.*)["”]\s*$', og_desc, re.S)
        bio = _clean_text(m_bio.group(1) if m_bio else og_desc, 500)

    emails, phones = extract_contact_hints(f"{bio or ''} {text[:3000]}")
    external_url = _extract_external_url(soup, "instagram")

    data: dict[str, Any] = {
        "url": url,
        "handle": handle,
        "fullName": full_name,
        "bio": bio,
        "followers": followers,
        "following": following,
        "postsCount": posts_count,
        "isVerified": bool(soup.find(True, attrs={"aria-label": re.compile(r"verified", re.I)})),
        "externalUrl": external_url,
        "email": emails[0] if emails else None,
        "phone": phones[0] if phones else None,
        "scrapedAt": utc_now().isoformat(),
    }
    if extract_posts:
        time_el = soup.find("time")
        if time_el:
            raw_dt = time_el.get("datetime") or time_el.get_text(" ", strip=True)
            dt_str = " ".join(raw_dt) if isinstance(raw_dt, list) else str(raw_dt)
            data["latestPostDate"] = _clean_text(dt_str, 80)
    return {k: v for k, v in data.items() if v is not None}


def parse_linkedin_html(
    url: str, html_text: str, *, extract_posts: bool = False
) -> dict[str, Any]:
    soup = BeautifulSoup(html_text or "", "html.parser")
    text = soup.get_text(" ", strip=True)
    og_title = _meta_content(soup, "og:title")
    og_desc = _meta_content(soup, "og:description") or _meta_content(soup, "description")
    kind = "person" if "/in/" in urlsplit(url).path.lower() else "company"

    name = None
    h1 = soup.find("h1")
    if h1:
        name = _clean_text(h1.get_text(" ", strip=True), 200)
    if not name and og_title:
        name = _clean_text(re.sub(r"\s*\|\s*LinkedIn\s*$", "", og_title, flags=re.I), 200)

    headline = None
    sub = soup.select_one(
        ".text-body-medium.break-words, .org-top-card-summary__tagline, "
        "[data-test-id='about-us__description']"
    )
    if sub:
        headline = _clean_text(sub.get_text(" ", strip=True), 300)

    followers = None
    m_f = re.search(r"([\d.,]+\s*[kKmMbB]?)\s+followers?", text, re.I)
    if m_f:
        followers = parse_compact_count(m_f.group(1))

    employees = None
    m_emp = re.search(
        r"(\d[\d,]*\s*[-–]\s*\d[\d,]*\s+employees|\d[\d,]*\+?\s+employees)",
        text,
        re.I,
    )
    if m_emp:
        employees = _clean_text(m_emp.group(1), 60)

    industry = None
    ind_el = soup.select_one(".org-top-card-summary-info-list__info-item")
    if ind_el:
        industry = _clean_text(ind_el.get_text(" ", strip=True), 120)

    location = None
    loc_el = soup.select_one(".text-body-small.inline.t-black--light.break-words")
    if loc_el:
        location = _clean_text(loc_el.get_text(" ", strip=True), 120)

    about = _clean_text(og_desc, 600)
    emails, phones = extract_contact_hints(f"{headline or ''} {about or ''} {text[:3500]}")
    website = _extract_external_url(soup, "linkedin")

    data: dict[str, Any] = {
        "url": url,
        "kind": kind,
        "name": name,
        "headline": headline,
        "about": about,
        "industry": industry,
        "location": location,
        "employees": employees,
        "followers": followers,
        "website": website,
        "email": emails[0] if emails else None,
        "phone": phones[0] if phones else None,
        "scrapedAt": utc_now().isoformat(),
    }
    if extract_posts:
        time_el = soup.find("time")
        if time_el:
            raw_dt = time_el.get("datetime") or time_el.get_text(" ", strip=True)
            dt_str = " ".join(raw_dt) if isinstance(raw_dt, list) else str(raw_dt)
            data["latestPostDate"] = _clean_text(dt_str, 80)
    return {k: v for k, v in data.items() if v is not None}


_PARSERS = {
    "facebook": parse_facebook_html,
    "instagram": parse_instagram_html,
    "linkedin": parse_linkedin_html,
}


async def _scrape_profile_async(
    platform: str,
    url: str,
    storage_state: dict[str, Any],
    *,
    extract_posts: bool,
    timeout_ms: int,
) -> SocialScrapeResult:
    from playwright.async_api import async_playwright

    meta = PLATFORM_META[platform]
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(storage_state=storage_state)  # type: ignore[arg-type]
            page = await context.new_page()
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            if resp is not None and resp.status == 429:
                return SocialScrapeResult(
                    status="rate_limited",
                    platform=platform,
                    url=url,
                    summary=f"{meta['label']} returned HTTP 429 — halted to protect account",
                    error=f"HTTP 429 from {meta['label']}",
                    account_issue="rate_limited",
                )
            if resp is not None and resp.status == 404:
                return SocialScrapeResult(
                    status="skipped",
                    platform=platform,
                    url=url,
                    summary=f"{meta['label']} profile not found (HTTP 404)",
                )

            try:
                await page.wait_for_timeout(1800)
            except Exception:  # noqa: BLE001
                pass

            cur_url = page.url or url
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

            wall = _detect_wall_in_url(platform, cur_url, title, body_text)
            if wall == "needs_reauth":
                return SocialScrapeResult(
                    status="needs_reauth",
                    platform=platform,
                    url=url,
                    summary=f"{meta['label']} requested login/verification — halted",
                    error=f"Redirected to login/checkpoint ({cur_url[:140]})",
                    account_issue="needs_reauth",
                )
            if wall == "rate_limited":
                return SocialScrapeResult(
                    status="rate_limited",
                    platform=platform,
                    url=url,
                    summary=f"{meta['label']} rate-limited this session — halted",
                    error="Platform rate limit message detected",
                    account_issue="rate_limited",
                )

            html_text = await page.content()
            parsed = _PARSERS[platform](cur_url, html_text, extract_posts=extract_posts)
            parsed["url"] = url
            meaningful = [
                k
                for k, v in parsed.items()
                if k not in {"url", "scrapedAt", "kind", "isVerified"} and v is not None
            ]
            if not meaningful:
                return SocialScrapeResult(
                    status="skipped",
                    platform=platform,
                    url=url,
                    data=parsed,
                    summary=f"Visited {meta['label']} page but found no extractable fields",
                )
            return SocialScrapeResult(
                status="enriched",
                platform=platform,
                url=url,
                data=parsed,
                summary=f"Scraped {meta['label']} ({', '.join(meaningful[:4])})",
            )
        finally:
            await browser.close()


def scrape_social_profile(
    platform: str,
    url: str,
    storage_state: dict[str, Any],
    *,
    extract_posts: bool = False,
    timeout_ms: int | None = None,
) -> SocialScrapeResult:
    """Synchronous entry point running one authenticated Playwright profile fetch."""
    t_ms = timeout_ms or get_settings().social_scrape_timeout_ms
    try:
        return _run_async(
            _scrape_profile_async(
                platform,
                url,
                storage_state,
                extract_posts=extract_posts,
                timeout_ms=t_ms,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return SocialScrapeResult(
            status="failed",
            platform=platform,
            url=url,
            summary=f"{PLATFORM_META[platform]['label']} scrape failed",
            error=str(exc)[:300],
        )


def _merge_csv(existing: str | None, value: str, cap: int) -> str:
    curr = [p.strip() for p in (existing or "").split(",") if p.strip()]
    if value.strip().lower() in {p.lower() for p in curr}:
        return ", ".join(curr)[:cap]
    curr.append(value.strip())
    return ", ".join(curr)[:cap]


def apply_social_scrape_to_result(
    result: Result,
    platform: str,
    scrape_res: SocialScrapeResult,
    *,
    auto_backfill_contacts: bool = True,
    overwrite: bool = False,
) -> list[str]:
    """Persist structured social profile data and optionally backfill core lead fields."""
    updated: list[str] = []
    if scrape_res.data:
        curr_json = dict(result.social_enrichment_json or {})
        curr_json[platform] = scrape_res.data
        result.social_enrichment_json = curr_json
        updated.append(f"{platform}_profile")

    if not auto_backfill_contacts or not scrape_res.data:
        return updated

    email = scrape_res.data.get("email")
    if isinstance(email, str) and email.strip():
        if overwrite or not (result.email or "").strip():
            result.email = (
                email.strip()[:EMAIL_COLUMN_CHARS]
                if overwrite
                else _merge_csv(result.email, email, EMAIL_COLUMN_CHARS)
            )
            if not result.email_source or overwrite:
                result.email_source = f"{platform} profile"
            updated.append("email")

    phone = scrape_res.data.get("phone")
    if isinstance(phone, str) and phone.strip():
        if overwrite or not (result.phone or "").strip():
            result.phone = (
                phone.strip()[:PHONE_COLUMN_CHARS]
                if overwrite
                else _merge_csv(result.phone, phone, PHONE_COLUMN_CHARS)
            )
            if not result.phone_source or overwrite:
                result.phone_source = f"{platform} profile"
            updated.append("phone")

    website = scrape_res.data.get("website") or scrape_res.data.get("externalUrl")
    if isinstance(website, str) and website.strip():
        if overwrite or not (result.website or "").strip():
            result.website = website.strip()[:500]
            updated.append("website")

    if (
        platform == "linkedin"
        and scrape_res.data.get("kind") == "person"
        and isinstance(scrape_res.data.get("name"), str)
        and scrape_res.data["name"].strip()
    ):
        if overwrite or not (result.decision_maker or "").strip():
            result.decision_maker = scrape_res.data["name"].strip()[:500]
            updated.append("decision_maker")

    return updated


def extract_social_node_account_ids(data: dict[str, Any]) -> list[str]:
    """Return configured social account IDs from `socialAccountIds` or `accountIds`/`accountId`."""
    ids: list[str] = []
    for key in ("socialAccountIds", "accountIds"):
        raw_list = data.get(key)
        if isinstance(raw_list, list):
            for item in raw_list:
                cleaned = str(item or "").strip()
                if cleaned and cleaned not in ids:
                    ids.append(cleaned)
    single = str(data.get("accountId") or "").strip()
    if single and single not in ids:
        ids.insert(0, single)
    return ids


def _select_social_account(
    db: Session,
    automation: Automation,
    platform: str,
    data: dict[str, Any],
    now_utc: datetime,
) -> tuple[SocialAccount | None, datetime | None, str | None]:
    acc_ids = extract_social_node_account_ids(data)
    if not acc_ids:
        return None, None, f"No {PLATFORM_META[platform]['label']} account selected on this node"

    pool: list[SocialAccount] = []
    for raw in acc_ids:
        try:
            aid = uuid.UUID(raw)
        except ValueError:
            continue
        acc = db.get(SocialAccount, aid)
        if acc is not None and acc.owner_id == automation.owner_id and acc.platform == platform:
            pool.append(acc)

    if not pool:
        return None, None, f"Configured {PLATFORM_META[platform]['label']} account(s) not found"

    healthy = [a for a in pool if a.status == "connected"]
    if not healthy:
        statuses = ", ".join(sorted({a.status for a in pool}))
        return (
            None,
            None,
            (
                f"All selected {PLATFORM_META[platform]['label']} accounts "
                f"require attention ({statuses})"
            ),
        )

    start_idx = int(automation.rotation_index or 0) % len(healthy)
    earliest_retry: datetime | None = None
    for offset in range(len(healthy)):
        idx = (start_idx + offset) % len(healthy)
        candidate = healthy[idx]
        allowed, retry_at, locked_acc = try_claim_social_scrape_slot(db, candidate.id, now_utc)
        if allowed and locked_acc is not None:
            automation.rotation_index = (idx + 1) % max(1, len(healthy))
            return locked_acc, None, None
        if retry_at and (earliest_retry is None or retry_at < earliest_retry):
            earliest_retry = retry_at

    return None, earliest_retry or (now_utc + timedelta(minutes=2)), None


def _is_recently_scraped(
    result: Result, platform: str, within_days: int, now_utc: datetime
) -> bool:
    if within_days <= 0:
        return False
    existing = (result.social_enrichment_json or {}).get(platform)
    if not isinstance(existing, dict):
        return False
    raw_ts = existing.get("scrapedAt")
    if not raw_ts:
        return False
    try:
        scraped_dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        if scraped_dt.tzinfo is not None:
            scraped_dt = scraped_dt.replace(tzinfo=None)
    except ValueError:
        return False
    return (now_utc - scraped_dt) < timedelta(days=within_days)


def execute_social_scraper_node(
    db: Session,
    *,
    automation: Automation,
    enrollment: AutomationEnrollment,
    result: Result,
    node_type: str,
    data: dict[str, Any],
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Execute a `facebook_scraper`, `instagram_scraper`, or `linkedin_scraper` node.

    Returns dict with keys:
      `outcome`, `summary`, `retry_at`, `details`, `error`
    """
    now = now_utc or utc_now()
    platform = NODE_TYPE_TO_PLATFORM[node_type]
    plat_label = PLATFORM_META[platform]["label"]

    raw_url = getattr(result, platform, None)
    target_url = validate_social_url(raw_url, platform)
    if not target_url:
        return {
            "outcome": "skipped",
            "summary": f"Skipped: lead has no valid {plat_label} URL",
            "retry_at": None,
            "details": {"platform": platform},
            "error": None,
        }

    try:
        skip_days = max(0, min(365, int(data.get("skipIfScrapedWithinDays", 30))))
    except (TypeError, ValueError):
        skip_days = 30
    if _is_recently_scraped(result, platform, skip_days, now):
        return {
            "outcome": "skipped",
            "summary": f"Skipped: {plat_label} profile already scraped within {skip_days}d",
            "retry_at": None,
            "details": {"platform": platform, "url": target_url},
            "error": None,
        }

    account, retry_at, fatal_err = _select_social_account(db, automation, platform, data, now)
    if fatal_err:
        on_err = str(data.get("onSessionError") or "pause_wait").lower()
        return {
            "outcome": "needs_reauth" if "require attention" in fatal_err else "failed",
            "summary": fatal_err,
            "retry_at": (now + timedelta(minutes=15)) if on_err == "pause_wait" else None,
            "details": {"platform": platform, "url": target_url},
            "error": fatal_err,
        }
    if account is None:
        return {
            "outcome": "deferred",
            "summary": f"Waiting for {plat_label} account cooldown / daily cap",
            "retry_at": retry_at,
            "details": {"platform": platform, "url": target_url},
            "error": None,
        }

    try:
        storage_state = decrypt_json(account.session_encrypted)
    except CredentialCryptoError as exc:
        mark_social_account_issue(
            db,
            account,
            status="error",
            error="Could not decrypt stored session cookies; please re-login.",
            now_utc=now,
        )
        return {
            "outcome": "failed",
            "summary": f"Could not decrypt {plat_label} session for '{account.label}'",
            "retry_at": None,
            "details": {"platform": platform, "accountId": str(account.id)},
            "error": str(exc),
        }

    extract_posts = bool(data.get("extractPosts", False))
    auto_backfill = data.get("autoBackfillContacts") is not False
    overwrite = bool(data.get("overwrite", False))

    scrape_res = scrape_social_profile(
        platform,
        target_url,
        storage_state,
        extract_posts=extract_posts,
    )

    if scrape_res.account_issue == "needs_reauth":
        mark_social_account_issue(
            db,
            account,
            status="needs_reauth",
            error=scrape_res.error or f"{plat_label} requested login or verification",
            now_utc=now,
        )
        on_err = str(data.get("onSessionError") or "pause_wait").lower()
        return {
            "outcome": "needs_reauth",
            "summary": f"{plat_label} session '{account.label}' needs re-login",
            "retry_at": (now + timedelta(minutes=15)) if on_err == "pause_wait" else None,
            "details": {"platform": platform, "accountId": str(account.id), "url": target_url},
            "error": scrape_res.error,
        }

    if scrape_res.account_issue == "rate_limited":
        mark_social_account_issue(
            db,
            account,
            status="rate_limited",
            error=scrape_res.error or f"{plat_label} rate limit detected",
            cooldown_minutes=60,
            now_utc=now,
        )
        on_err = str(data.get("onSessionError") or "pause_wait").lower()
        return {
            "outcome": "rate_limited",
            "summary": f"{plat_label} rate-limited '{account.label}' (cooling down 60m)",
            "retry_at": (now + timedelta(minutes=60)) if on_err == "pause_wait" else None,
            "details": {"platform": platform, "accountId": str(account.id), "url": target_url},
            "error": scrape_res.error,
        }

    if scrape_res.status == "failed":
        return {
            "outcome": "failed",
            "summary": scrape_res.summary,
            "retry_at": None,
            "details": {"platform": platform, "accountId": str(account.id), "url": target_url},
            "error": scrape_res.error,
        }

    if scrape_res.status == "skipped":
        return {
            "outcome": "skipped",
            "summary": scrape_res.summary,
            "retry_at": None,
            "details": {"platform": platform, "accountId": str(account.id), "url": target_url},
            "error": None,
        }

    updated_fields = apply_social_scrape_to_result(
        result,
        platform,
        scrape_res,
        auto_backfill_contacts=auto_backfill,
        overwrite=overwrite,
    )
    return {
        "outcome": "enriched",
        "summary": scrape_res.summary,
        "retry_at": None,
        "details": {
            "platform": platform,
            "accountId": str(account.id),
            "url": target_url,
            "updatedFields": updated_fields,
        },
        "error": None,
    }
