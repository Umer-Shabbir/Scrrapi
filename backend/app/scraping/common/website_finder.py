"""Finds/validates a business's website, or searches Startpage (and optional Search APIs)
when the listing has none or points at a directory/social page.

Legacy equivalent: WebMiner.GetWeb / FindCorrectWeb / SearchWebOnStartpage.
"""

from __future__ import annotations

import logging
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from app.core.config import get_settings
from app.marketing.webhook import (
    async_safe_httpx_request,
    safe_httpx_request,
    validate_webhook_url,
)

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 10.0
MAX_CANDIDATES = 6
MAX_RESPONSE_BYTES = 1024 * 1024  # 1 MiB cap on fetched HTML bodies

# Startpage's "no-JS" results page: plain HTML, and organic result links point
# straight at the destination rather than bouncing through startpage.com like
# Google's `/url?q=` redirects do -- so this can be scraped with a plain HTTP
# GET, no browser needed.
STARTPAGE_SEARCH_URL = "https://www.startpage.com/sp/search"

# Directory/social/aggregator domains that routinely outrank a small
# business's own site in search results. Never worth returning as "the"
# website even when they're the top hit -- these are listing pages *about*
# the business, not the business's own site.
SKIP_DOMAINS = {
    # Social & video
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "twitter.com",
    "x.com",
    "threads.net",
    "tiktok.com",
    "youtube.com",
    "vimeo.com",
    "pinterest.com",
    "reddit.com",
    "nextdoor.com",
    "whatsapp.com",
    # Search engines & tech platforms
    "google.com",
    "bing.com",
    "yahoo.com",
    "duckduckgo.com",
    "startpage.com",
    "apple.com",
    "play.google.com",
    "microsoft.com",
    "wikipedia.org",
    # General directories & review aggregators
    "yelp.com",
    "yellowpages.com",
    "superpages.com",
    "dexknows.com",
    "citysearch.com",
    "hotfrog.com",
    "bbb.org",
    "mapquest.com",
    "tripadvisor.com",
    "foursquare.com",
    "trustpilot.com",
    "birdeye.com",
    "podium.com",
    "alignable.com",
    "manta.com",
    "chamberofcommerce.com",
    # Jobs & company databases
    "indeed.com",
    "glassdoor.com",
    "crunchbase.com",
    "bloomberg.com",
    "dnb.com",
    "zoominfo.com",
    "rocketreach.co",
    "apollo.io",
    "opencorporates.com",
    # Home services
    "angi.com",
    "thumbtack.com",
    "houzz.com",
    "porch.com",
    "homeadvisor.com",
    "bark.com",
    # Healthcare
    "healthgrades.com",
    "zocdoc.com",
    "webmd.com",
    "vitals.com",
    "ratemds.com",
    "hhs.gov",
    # Legal
    "avvo.com",
    "justia.com",
    "lawyers.com",
    "findlaw.com",
    "martindale.com",
    # Real estate
    "zillow.com",
    "realtor.com",
    "redfin.com",
    "trulia.com",
    "apartments.com",
    # Food & marketplaces
    "opentable.com",
    "doordash.com",
    "ubereats.com",
    "grubhub.com",
    "instacart.com",
    "amazon.com",
    "etsy.com",
    "ebay.com",
    "gofundme.com",
    "meetup.com",
    "eventbrite.com",
}

_JUNK_HOSTS = frozenset({"localhost", "n/a", "na", "none", "null", "unknown", "tbd"})
_CHALLENGE_MARKERS = (
    "verify you are human",
    "are you a robot",
    "unusual traffic",
    "captcha-block",
    "please enable javascript to verify",
)


def _safe_http_url(raw_url: str | None) -> str | None:
    """Return a safe `http(s)` URL string, rejecting junk, non-HTTP schemes, and private IPs."""
    if not raw_url:
        return None
    url = raw_url.strip()
    if not url or url.lower() in _JUNK_HOSTS:
        return None

    if ":" in url:
        maybe_scheme, rest = url.split(":", 1)
        if maybe_scheme.isalpha() and not rest.startswith("//"):
            if maybe_scheme.lower() not in {"http", "https"}:
                return None
        elif maybe_scheme.isalpha() and maybe_scheme.lower() not in {"http", "https"}:
            return None

    if not urlparse(url).scheme:
        url = f"https://{url}"

    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or "." not in host or " " in host or host in _JUNK_HOSTS:
        return None

    # Block literal loopback / link-local / private / metadata / IPv4-mapped / non-canonical IPs
    safe_url, err = validate_webhook_url(url, resolve_dns=False)
    if err or not safe_url:
        return None
    return safe_url


def is_directory_url(url: str | None) -> bool:
    """Return True if `url` points at a social profile, directory, or aggregator domain."""
    if not url:
        return False
    safe = _safe_http_url(url)
    if not safe:
        return False
    return _is_skipped(_registrable_domain(safe))


async def verify_website_detailed(
    candidate_url: str, *, client: httpx.AsyncClient | None = None
) -> tuple[str | None, str]:
    """Verify a candidate URL and return `(final_url_or_None, status)`.

    `status` is one of:
    - `"ok"`: resolved with 2xx/3xx
    - `"dead"`: 404/410 or DNS/connect failure
    - `"blocked"`: 403/429/503 (often Cloudflare/WAF blocking automated checks)
    - `"error"`: timeout or other transient 4xx/5xx/HTTP error
    - `"invalid"`: blank, junk, non-HTTP(S), or disallowed host/IP
    """
    safe_url = _safe_http_url(candidate_url)
    if not safe_url:
        return None, "invalid"

    if client is not None:
        return await _fetch_final_url_detailed(safe_url, client)

    async with _default_client() as owned_client:
        return await _fetch_final_url_detailed(safe_url, owned_client)


async def get_website(candidate_url: str, *, client: httpx.AsyncClient | None = None) -> str | None:
    """Confirm a candidate URL from a listing actually resolves/loads.

    Returns the final URL after redirects (so `http://` -> `https://` and
    bare-domain -> `www.` bounces resolve to the canonical form the browser
    would land on), or `None` if the request errors out entirely or comes
    back with a 4xx/5xx.
    """
    final_url, status = await verify_website_detailed(candidate_url, client=client)
    return final_url if status == "ok" else None


async def search_website_on_startpage(
    business_name: str, location: str, *, client: httpx.AsyncClient | None = None
) -> str | None:
    """Search `<business_name> <location>` on Startpage when a listing has no website.

    Requires a non-empty `business_name` (never searches just a city name).
    Reuses a single HTTP client for search + candidate checks, caps validation
    to `MAX_CANDIDATES`, skips directory/social domains both before AND after
    redirects, and rejects captcha/challenge pages.
    """
    biz = (business_name or "").strip()
    if not biz:
        return None
    query = " ".join(part.strip() for part in (biz, location) if part.strip())

    if client is not None:
        return await _search_startpage_with_client(query, client)

    async with _default_client() as owned_client:
        return await _search_startpage_with_client(query, owned_client)


async def _search_startpage_with_client(query: str, client: httpx.AsyncClient) -> str | None:
    html = await _fetch_startpage_html(query, client)
    if html is None:
        return None

    for candidate in _result_urls(html)[:MAX_CANDIDATES]:
        validated, status = await _fetch_final_url_detailed(candidate, client)
        if status == "ok" and validated:
            final_domain = _registrable_domain(validated)
            if final_domain and not _is_skipped(final_domain):
                return validated
    return None


def _pick_website_from_api_items(items: list[dict[str, str]]) -> list[str]:
    urls: list[str] = []
    for item in items:
        safe = _safe_http_url(item.get("link"))
        if not safe:
            continue
        domain = _registrable_domain(safe)
        if not domain or _is_skipped(domain):
            continue
        if safe not in urls:
            urls.append(safe)
    return urls


def search_website_via_api(
    business_name: str,
    location: str,
    *,
    api_keys: dict[str, str | None],
    client: httpx.Client | None = None,
) -> tuple[str | None, str | None]:
    """Fallback website lookup using configured Search APIs (Serper / Brave / SerpAPI).

    Returns `(validated_url_or_None, provider_used_or_None)`.
    """
    biz = (business_name or "").strip()
    if not biz:
        return None, None
    query = " ".join(part.strip() for part in (biz, location) if part.strip())

    from app.marketing.enrichment.xray_search import (
        _search_brave,
        _search_serpapi,
        _search_serper,
    )

    providers = [
        ("serper", _search_serper),
        ("brave", _search_brave),
        ("serpapi", _search_serpapi),
    ]

    def _run_with(http: httpx.Client) -> tuple[str | None, str | None]:
        for name, fn in providers:
            key = (api_keys.get(name) or "").strip()
            if not key:
                continue
            try:
                items = fn(query, key, http)
            except httpx.HTTPError as exc:
                logger.info("website search API %s failed: %s", name, exc)
                continue
            for candidate in _pick_website_from_api_items(items)[:MAX_CANDIDATES]:
                try:
                    resp, _ = safe_httpx_request(
                        "GET",
                        candidate,
                        client=http,
                        max_redirects=5,
                        max_bytes=256 * 1024,
                        resolve_dns=True,
                    )
                except httpx.HTTPError:
                    continue
                if resp.status_code >= 400:
                    continue
                final_url = _safe_http_url(str(resp.url))
                if not final_url:
                    continue
                final_domain = _registrable_domain(final_url)
                if final_domain and not _is_skipped(final_domain):
                    return final_url, name
        return None, None

    if client is not None:
        return _run_with(client)

    settings = get_settings()
    headers = {"User-Agent": settings.default_user_agent} if settings.default_user_agent else {}
    with httpx.Client(follow_redirects=False, timeout=REQUEST_TIMEOUT, headers=headers) as owned:
        return _run_with(owned)


def _default_client() -> httpx.AsyncClient:
    settings = get_settings()
    headers = {"User-Agent": settings.default_user_agent} if settings.default_user_agent else {}
    return httpx.AsyncClient(follow_redirects=False, timeout=REQUEST_TIMEOUT, headers=headers)


def _registrable_domain(url: str) -> str:
    return urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")


def _is_skipped(domain: str) -> bool:
    """Whether `domain` is (or sits under) one of `SKIP_DOMAINS`."""
    return any(domain == skip or domain.endswith(f".{skip}") for skip in SKIP_DOMAINS)


async def _fetch_final_url_detailed(url: str, client: httpx.AsyncClient) -> tuple[str | None, str]:
    try:
        response, _ = await async_safe_httpx_request(
            "GET",
            url,
            client=client,
            max_redirects=5,
            max_bytes=256 * 1024,
            resolve_dns=True,
        )
    except httpx.InvalidURL:
        return None, "invalid"
    except httpx.ConnectError:
        return None, "dead"
    except httpx.HTTPError:
        return None, "error"

    code = response.status_code
    if code in {403, 429, 503}:
        return None, "blocked"
    if code in {404, 410}:
        return None, "dead"
    if code >= 400:
        return None, "error"

    final_url = _safe_http_url(str(response.url))
    if not final_url:
        return None, "invalid"
    return final_url, "ok"


async def _fetch_startpage_html(query: str, client: httpx.AsyncClient) -> str | None:
    try:
        response, raw_body = await async_safe_httpx_request(
            "GET",
            STARTPAGE_SEARCH_URL,
            client=client,
            params={"query": query, "cat": "web"},
            max_redirects=5,
            max_bytes=MAX_RESPONSE_BYTES,
            resolve_dns=True,
        )
    except httpx.HTTPError:
        return None
    if response.status_code >= 400:
        return None
    if _is_challenge_url(str(response.url)):
        logger.info("startpage served a challenge page, skipping website search")
        return None
    encoding = response.encoding or "utf-8"
    text = raw_body.decode(encoding, errors="replace")
    if _is_challenge_html(text):
        logger.info("startpage served an inline challenge page, skipping website search")
        return None
    return text


def _is_challenge_url(url: str) -> bool:
    lowered = url.lower()
    return "captcha" in lowered or "/challenge" in lowered


def _is_challenge_html(html: str) -> bool:
    lowered = html.lower()
    has_organic = "w-gl__result" in lowered or "result-title" in lowered
    if has_organic:
        return False
    return any(marker in lowered for marker in _CHALLENGE_MARKERS)


def _result_urls(html: str) -> list[str]:
    """Extract organic result links from a Startpage results page, in rank order.

    Prefers organic result anchors so header/footer/nav links don't pollute
    candidates; falls back to all anchors when simplified HTML has no containers.
    """
    soup = BeautifulSoup(html, "html.parser")
    organic = soup.select(
        "a.w-gl__result-title[href], .w-gl__result a[href], "
        "a.result-link[href], a.result-title[href]"
    )
    anchors = organic if organic else soup.find_all("a", href=True)
    urls: list[str] = []
    for anchor in anchors:
        href = str(anchor["href"])
        safe = _safe_http_url(href)
        if not safe:
            continue
        domain = _registrable_domain(safe)
        if not domain or _is_skipped(domain):
            continue
        if safe not in urls:
            urls.append(safe)
    return urls
