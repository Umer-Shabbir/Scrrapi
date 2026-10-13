"""Lightweight website audit: SSL, load speed, mobile viewport, pixels, forms/booking."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import httpx

from app.core.config import get_settings
from app.marketing.webhook import safe_httpx_request
from app.scraping.common.website_finder import _safe_http_url, is_directory_url

_VIEWPORT_RE = re.compile(r'<meta[^>]+name=["\']viewport["\']', re.IGNORECASE)
_FORM_RE = re.compile(r"<form\b", re.IGNORECASE)
_BOOKING_RE = re.compile(
    r"calendly\.com|acuityscheduling|square\.site|setmore\.com|vagaro\.com|"
    r"mindbodyonline\.com|fresha\.com|booksy\.com|opentable\.com|resy\.com|"
    r"housecallpro\.com|getjobber\.com|servicetitan\.com|zocdoc\.com|"
    r"hsforms\.com|jotform\.com|typeform\.com|wpforms|wpcf7|gravityforms|"
    r"book\s*(now|online|appointment|a\s+call)",
    re.IGNORECASE,
)
_GA_RE = re.compile(
    r"googletagmanager\.com|google-analytics\.com|gtag\(|"
    r"clarity\.ms/tag/|plausible\.io/js/|matomo\.js|static\.hotjar\.com",
    re.IGNORECASE,
)
_META_PIXEL_RE = re.compile(
    r"connect\.facebook\.net/[^\"'>]+fbevents\.js|fbq\(", re.IGNORECASE
)
_MAX_HTML_CHARS = 300_000
_MAX_HTML_BYTES = 1024 * 1024  # 1 MiB hard cap before decoding


@dataclass(slots=True)
class SiteAuditResult:
    ok: bool
    has_ssl: bool = False
    response_ms: int = 0
    has_viewport: bool = False
    has_analytics: bool = False
    has_meta_pixel: bool = False
    has_form_or_booking: bool = False
    issues: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    summary: str = ""


def audit_website(
    website: str | None,
    *,
    slow_threshold_ms: int = 2500,
    client: httpx.Client | None = None,
) -> SiteAuditResult:
    if not website or not website.strip():
        return SiteAuditResult(
            ok=False, issues=["No website"], tags=["no-website"], summary="Lead has no website"
        )
    safe_url = _safe_http_url(website)
    if not safe_url:
        return SiteAuditResult(
            ok=False,
            issues=[],
            tags=[],
            summary=f"Invalid or disallowed website URL ({website.strip()[:60]})",
        )
    if is_directory_url(safe_url):
        return SiteAuditResult(
            ok=False,
            issues=[],
            tags=[],
            summary=f"Skipped directory/social URL ({safe_url[:80]})",
        )

    try:
        threshold = max(500, min(15_000, int(slow_threshold_ms)))
    except (TypeError, ValueError):
        threshold = 2500

    def _run(c: httpx.Client) -> SiteAuditResult:
        t0 = time.monotonic()
        try:
            resp, raw_body = safe_httpx_request(
                "GET",
                safe_url,
                client=c,
                max_redirects=5,
                max_bytes=_MAX_HTML_BYTES,
                resolve_dns=True,
            )
        except httpx.HTTPError as exc:
            # If caller supplied a bare domain and HTTPS handshake fails, retry HTTP to flag no-ssl
            if "://" not in website.strip() and safe_url.startswith("https://"):
                http_url = "http://" + safe_url[len("https://") :]
                t0 = time.monotonic()
                resp, raw_body = safe_httpx_request(
                    "GET",
                    http_url,
                    client=c,
                    max_redirects=5,
                    max_bytes=_MAX_HTML_BYTES,
                    resolve_dns=True,
                )
            else:
                raise exc

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        status_code = resp.status_code if isinstance(resp.status_code, int) else 200
        if status_code in {403, 429, 503}:
            return SiteAuditResult(
                ok=False,
                response_ms=elapsed_ms,
                issues=[],
                tags=[],
                summary=f"Audit blocked by WAF/bot check (HTTP {status_code})",
            )
        if status_code >= 400:
            return SiteAuditResult(
                ok=False,
                response_ms=elapsed_ms,
                issues=[f"HTTP {status_code} error"],
                tags=["broken-site"],
                summary=f"Website returned HTTP {status_code} ({elapsed_ms}ms)",
            )

        final_url = str(resp.url)
        if is_directory_url(final_url):
            return SiteAuditResult(
                ok=False,
                response_ms=elapsed_ms,
                issues=[],
                tags=[],
                summary=f"Redirected to directory/social site ({final_url[:80]})",
            )

        raw_ct = resp.headers.get("content-type", "") if hasattr(resp, "headers") else ""
        if isinstance(raw_ct, str) and raw_ct and "html" not in raw_ct.lower():
            return SiteAuditResult(
                ok=False,
                response_ms=elapsed_ms,
                issues=[],
                tags=[],
                summary=f"Skipped non-HTML response ({raw_ct.split(';')[0].strip()})",
            )

        encoding = resp.encoding or "utf-8"
        html = raw_body.decode(encoding, errors="replace")[:_MAX_HTML_CHARS]
        has_ssl = final_url.lower().startswith("https://")
        has_viewport = bool(_VIEWPORT_RE.search(html))
        has_analytics = bool(_GA_RE.search(html))
        has_meta_pixel = bool(_META_PIXEL_RE.search(html))
        has_form = bool(_FORM_RE.search(html) or _BOOKING_RE.search(html))

        issues: list[str] = []
        tags: list[str] = []
        if not has_ssl:
            issues.append("No SSL/HTTPS")
            tags.append("no-ssl")
        if elapsed_ms >= threshold:
            issues.append(f"Slow load ({elapsed_ms}ms)")
            tags.append("slow-site")
        if not has_viewport:
            issues.append("No mobile viewport meta")
            tags.append("not-mobile-friendly")
        if not has_analytics:
            issues.append("No analytics pixel")
            tags.append("no-analytics")
        if not has_meta_pixel:
            tags.append("no-meta-pixel")
        if not has_form:
            issues.append("No contact form or booking link")
            tags.append("no-booking-form")

        summary = (
            f"Audit {elapsed_ms}ms: {', '.join(issues)}"
            if issues
            else f"Audit OK ({elapsed_ms}ms, SSL, mobile, analytics, form)"
        )
        return SiteAuditResult(
            ok=True,
            has_ssl=has_ssl,
            response_ms=elapsed_ms,
            has_viewport=has_viewport,
            has_analytics=has_analytics,
            has_meta_pixel=has_meta_pixel,
            has_form_or_booking=has_form,
            issues=issues,
            tags=tags,
            summary=summary,
        )

    try:
        if client is not None:
            return _run(client)
        settings = get_settings()
        headers = {"User-Agent": settings.default_user_agent} if settings.default_user_agent else {}
        with httpx.Client(timeout=12.0, headers=headers, follow_redirects=False) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        return SiteAuditResult(
            ok=False,
            issues=[f"Site unreachable ({exc.__class__.__name__})"],
            tags=["broken-site"],
            summary=f"Website audit failed: {exc}",
        )
