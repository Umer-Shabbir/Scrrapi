"""Detects well-known CMS, pixel, chat, booking, and hosting tools from HTML & headers.

Signature matching is deliberately narrow (script/asset hosts, meta generator tags,
and unambiguous response headers) to avoid false positives from prose mentioning
a platform name.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping

import httpx

from app.core.config import get_settings
from app.scraping.common.website_finder import _safe_http_url, is_directory_url

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 10.0
MAX_HTML_CHARS = 300_000
MAX_SIGNATURES = 10
TECH_STACK_MAX_CHARS = 255

# Each signature is (display_name, html_pattern, optional_header_check).
# Order is display order.
_SIGNATURES: list[tuple[str, re.Pattern[str]]] = [
    # CMS / Website builders
    (
        "WordPress",
        re.compile(r"wp-content/|wp-includes/|generator[^>]{0,200}wordpress", re.IGNORECASE),
    ),
    (
        "WooCommerce",
        re.compile(r"woocommerce|wc-block|wc-cart-fragments", re.IGNORECASE),
    ),
    (
        "Shopify",
        re.compile(r"cdn\.shopify\.com|shopify-section|Shopify\.theme", re.IGNORECASE),
    ),
    (
        "Wix",
        re.compile(
            r"static\.wixstatic\.com|parastorage\.com|wixsite\.com|generator[^>]{0,120}wix",
            re.IGNORECASE,
        ),
    ),
    (
        "Squarespace",
        re.compile(
            r"static1\.squarespace\.com|assets\.squarespace\.com|squarespace-cdn\.com|"
            r"generator[^>]{0,120}squarespace",
            re.IGNORECASE,
        ),
    ),
    (
        "Webflow",
        re.compile(
            r"data-wf-site|assets\.website-files\.com|generator[^>]{0,120}webflow",
            re.IGNORECASE,
        ),
    ),
    (
        "Drupal",
        re.compile(r"drupal-settings-json|generator[^>]{0,120}drupal", re.IGNORECASE),
    ),
    (
        "Next.js",
        re.compile(r"__NEXT_DATA__|/_next/static/", re.IGNORECASE),
    ),
    (
        "GoDaddy Builder",
        re.compile(r"img1\.wsimg\.com|secureserver\.net|wsimg\.com/blobby", re.IGNORECASE),
    ),
    (
        "Weebly",
        re.compile(r"editmysite\.com|weebly\.com/weebly/", re.IGNORECASE),
    ),
    # Analytics & ad pixels
    (
        "Google Tag Manager",
        re.compile(r"googletagmanager\.com/gtm\.js", re.IGNORECASE),
    ),
    (
        "Google Analytics",
        re.compile(
            r"googletagmanager\.com/gtag/js|google-analytics\.com/analytics\.js|gtag\(",
            re.IGNORECASE,
        ),
    ),
    (
        "Meta Pixel",
        re.compile(r"connect\.facebook\.net/[^\"'>]+fbevents\.js|fbq\(", re.IGNORECASE),
    ),
    (
        "Hotjar",
        re.compile(r"static\.hotjar\.com|hjSettings", re.IGNORECASE),
    ),
    (
        "Microsoft Clarity",
        re.compile(r"clarity\.ms/tag/", re.IGNORECASE),
    ),
    # CRM / Email / Chat / Booking
    (
        "HubSpot",
        re.compile(r"js\.hs-scripts\.com|hs-analytics\.net|hsforms\.com", re.IGNORECASE),
    ),
    (
        "Mailchimp",
        re.compile(r"chimpstatic\.com|list-manage\.com", re.IGNORECASE),
    ),
    (
        "Klaviyo",
        re.compile(r"static\.klaviyo\.com|klaviyo\.com/onsite", re.IGNORECASE),
    ),
    (
        "Calendly",
        re.compile(r"assets\.calendly\.com|calendly\.com/assets/", re.IGNORECASE),
    ),
    (
        "Intercom",
        re.compile(r"widget\.intercom\.io", re.IGNORECASE),
    ),
    (
        "Zendesk",
        re.compile(r"static\.zdassets\.com|ekr\.zdassets\.com", re.IGNORECASE),
    ),
    (
        "Tidio",
        re.compile(r"code\.tidio\.co", re.IGNORECASE),
    ),
    (
        "Crisp",
        re.compile(r"client\.crisp\.chat", re.IGNORECASE),
    ),
    # Payments / Infra
    (
        "Stripe",
        re.compile(r"js\.stripe\.com", re.IGNORECASE),
    ),
    (
        "Cloudflare",
        re.compile(r"cdn-cgi/|cloudflare\.com/cdn-cgi", re.IGNORECASE),
    ),
]


def _detect_from_headers(headers: Mapping[str, str] | None) -> list[str]:
    if not headers:
        return []
    low = {k.lower(): str(v).lower() for k, v in headers.items()}
    found: list[str] = []
    server = low.get("server", "")
    powered = low.get("x-powered-by", "")
    if "cloudflare" in server or "cf-ray" in low:
        found.append("Cloudflare")
    if "x-shopify-stage" in low or "x-shopid" in low:
        found.append("Shopify")
    if "x-wix-request-id" in low:
        found.append("Wix")
    if "x-vercel-id" in low:
        found.append("Vercel")
    if "x-nf-request-id" in low or "netlify" in server:
        found.append("Netlify")
    if "wp engine" in powered or "wpe-backend" in low:
        found.append("WordPress")
    if "drupal" in low.get("x-generator", ""):
        found.append("Drupal")
    return found


def detect_tech_stack(html: str, headers: Mapping[str, str] | None = None) -> list[str]:
    """Return every matched signature in display order, capped at `MAX_SIGNATURES`."""
    found: list[str] = []
    if html:
        sample = html[:MAX_HTML_CHARS]
        for name, pattern in _SIGNATURES:
            if pattern.search(sample):
                found.append(name)
    for name in _detect_from_headers(headers):
        if name not in found:
            found.append(name)
    # Keep deterministic display order across HTML + header detections
    order = [name for name, _ in _SIGNATURES] + ["Vercel", "Netlify"]
    ordered = [name for name in order if name in found]
    return ordered[:MAX_SIGNATURES]


async def fetch_tech_stack(
    website: str | None, *, client: httpx.AsyncClient | None = None
) -> list[str]:
    """One GET on `website`'s home page, then `detect_tech_stack` on HTML & headers."""
    safe_url = _safe_http_url(website)
    if not safe_url or is_directory_url(safe_url):
        return []

    async def _fetch(active: httpx.AsyncClient) -> list[str]:
        try:
            response = await active.get(safe_url, timeout=REQUEST_TIMEOUT)
        except httpx.HTTPError:
            return []
        if response.status_code >= 400:
            return []
        final_url = _safe_http_url(str(response.url))
        if final_url and is_directory_url(final_url):
            return []
        content_type = response.headers.get("content-type", "").lower()
        if content_type and "html" not in content_type:
            return []
        return detect_tech_stack(response.text, headers=response.headers)

    if client is not None:
        return await _fetch(client)

    settings = get_settings()
    headers = {"User-Agent": settings.default_user_agent} if settings.default_user_agent else {}
    async with httpx.AsyncClient(follow_redirects=True, headers=headers) as owned_client:
        return await _fetch(owned_client)
