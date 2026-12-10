"""Lightweight website audit: SSL, load speed, mobile viewport, pixels, forms/booking."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import httpx

_VIEWPORT_RE = re.compile(r'<meta[^>]+name=["\']viewport["\']', re.IGNORECASE)
_FORM_RE = re.compile(r"<form\b", re.IGNORECASE)
_BOOKING_RE = re.compile(r"calendly\.com|acuityscheduling|square\.site|book\s*(now|online)", re.I)
_GA_RE = re.compile(r"googletagmanager\.com|google-analytics\.com|gtag\(", re.IGNORECASE)
_META_PIXEL_RE = re.compile(r"connect\.facebook\.net|fbq\(", re.IGNORECASE)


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
    url = website.strip()
    if "://" not in url:
        url = f"https://{url}"

    def _run(c: httpx.Client) -> SiteAuditResult:
        t0 = time.monotonic()
        resp = c.get(url, follow_redirects=True)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        final_url = str(resp.url)
        html = resp.text[:300_000] if resp.text else ""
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
        if elapsed_ms >= slow_threshold_ms:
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
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        return SiteAuditResult(
            ok=False,
            issues=[f"Site unreachable ({exc.__class__.__name__})"],
            tags=["broken-site"],
            summary=f"Website audit failed: {exc}",
        )
