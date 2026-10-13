"""Public Search 'X-Ray' decision-maker lookup via official Search APIs.

Queries Serper.dev, Brave Search API, or SerpAPI for public indexed LinkedIn
profile snippets matching `"<business>" "<city>" (owner OR founder OR CEO)
site:linkedin.com/in` — never accesses LinkedIn directly.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

_TITLE_SPLIT_RE = re.compile(r"\s*[-–—|·•]\s*")
_WORD_RE = re.compile(r"[a-z0-9]+")
_DEFAULT_TITLES = "owner OR founder OR CEO OR president OR partner"

VALID_XRAY_PROVIDERS = ("auto", "serper", "brave", "serpapi")

_BIZ_NOISE_WORDS = frozenset(
    {
        "the", "and", "of", "llc", "inc", "ltd", "limited", "corp", "corporation",
        "co", "plc", "pllc", "llp", "group", "holdings",
    }
)
_NON_PERSON_WORDS = frozenset(
    {
        "llc", "inc", "ltd", "corp", "company", "services", "service", "plumbing",
        "roofing", "dental", "clinic", "studio", "official", "hiring", "jobs",
        "career", "careers", "linkedin", "profile", "profiles", "directory",
        "team", "admin", "support", "contact", "top", "best", "login", "signup",
    }
)
_PRIORITY_ROLE_RE = re.compile(
    r"\b(owner|co-?founder|founder|ceo|chief executive|president|managing partner|"
    r"partner|principal|proprietor|director|md|general manager)\b",
    re.IGNORECASE,
)
_FORMER_RE = re.compile(r"\b(former|ex-|retired|past)\b", re.IGNORECASE)


@dataclass(slots=True)
class XRayResult:
    found: bool
    provider: str
    decision_maker: str | None = None
    linkedin_url: str | None = None
    query: str = ""
    summary: str = ""


_SECRET_QUERY_RE = re.compile(
    r"([?&](?:api_key|api_token|api|key|guid)=)[^&\s'\"\]\)]+",
    re.IGNORECASE,
)
_MAX_QUERY_TERM_LEN = 120
_MAX_TITLES_LEN = 160


def redact_query_secrets(text: str) -> str:
    """Redact credential query parameters before logging or persisting summaries."""
    return _SECRET_QUERY_RE.sub(r"\1REDACTED", text or "")


def _parse_retry_after_s(resp: httpx.Response | None) -> int | None:
    if resp is None:
        return None
    raw = (resp.headers.get("retry-after") or "").strip()
    if not raw:
        return None
    try:
        return max(1, min(3600, int(raw)))
    except ValueError:
        return None


def _sanitize_query_term(value: str) -> str:
    cleaned = html.unescape(value or "")
    cleaned = re.sub(r'[|•—–].*$', "", cleaned)
    cleaned = cleaned.replace('"', " ")
    return re.sub(r"\s+", " ", cleaned).strip()[:_MAX_QUERY_TERM_LEN]


def _normalize_titles_clause(titles: str | None) -> str:
    raw = (titles or _DEFAULT_TITLES).strip()
    if not raw:
        return _DEFAULT_TITLES
    raw = re.sub(r'["\'()]+', " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()[:_MAX_TITLES_LEN]
    if not raw:
        return _DEFAULT_TITLES
    # Allow users to type comma-separated titles ("owner, founder, CEO")
    if "," in raw and " or " not in raw.lower():
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if parts:
            return " OR ".join(parts)
    return raw


def _name_tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {t for t in _WORD_RE.findall(text.lower()) if t not in _BIZ_NOISE_WORDS and len(t) > 1}


def build_xray_query(
    business_name: str,
    city: str | None = None,
    titles: str | None = None,
    site: str = "linkedin.com/in",
) -> str:
    biz = _sanitize_query_term(business_name)
    if not biz:
        return ""
    role_clause = _normalize_titles_clause(titles)
    parts = [f'"{biz}"']
    clean_city = _sanitize_query_term(city or "")
    if clean_city:
        parts.append(f'"{clean_city}"')
    parts.append(f"({role_clause})")
    if site and site.strip():
        parts.append(f"site:{site.strip()}")
    return " ".join(parts)


def _normalize_linkedin_profile_url(url: str) -> str | None:
    if not url:
        return None
    raw = url.strip().split("?", 1)[0].split("#", 1)[0]
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    if not (host == "linkedin.com" or host.endswith(".linkedin.com")):
        return None
    if "/in/" not in path.lower() or "/in/dir/" in path.lower():
        return None
    slug = path.split("/in/", 1)[1].strip("/")
    if not slug or len(slug) < 2:
        return None
    return f"https://{host}{path}"[:500]


def parse_linkedin_snippet(title: str, url: str) -> tuple[str | None, str | None]:
    """Parse `'Sarah Jenkins - Owner at Acme | LinkedIn'` -> `(dm_name_and_role, clean_url)`."""
    if not title:
        return None, None
    norm_url = _normalize_linkedin_profile_url(url)
    if not norm_url:
        return None, None
    decoded = html.unescape(title)
    cleaned = re.sub(r"\s*\|\s*linkedin.*$", "", decoded, flags=re.IGNORECASE).strip()
    parts = [p.strip() for p in _TITLE_SPLIT_RE.split(cleaned) if p.strip()]
    if not parts:
        return None, None
    person = parts[0].strip(" ,.")
    # Strip trailing credentials after comma (e.g. "Sarah Jenkins, DDS")
    person_core = person.split(",", 1)[0].strip()
    words = person_core.split()
    if len(words) < 2 or len(words) > 4:
        return None, None
    if any(ch.isdigit() for ch in person_core):
        return None, None
    word_set = {re.sub(r"[^a-z]", "", w.lower()) for w in words}
    if word_set & _NON_PERSON_WORDS:
        return None, None

    role = parts[1] if len(parts) > 1 else ""
    dm = f"{person}, {role}" if role else person
    return dm[:250], norm_url


def _score_candidate(
    item: dict[str, str],
    *,
    business_name: str,
    require_biz_match: bool,
) -> tuple[int, float, int, int, str, str] | None:
    title = item.get("title", "")
    snippet = item.get("snippet", "")
    link = item.get("link", "")
    dm, li_url = parse_linkedin_snippet(title, link)
    if not dm or not li_url:
        return None

    biz_tokens = _name_tokens(business_name)
    hay_tokens = _name_tokens(f"{title} {snippet}")
    overlap = len(biz_tokens & hay_tokens) / len(biz_tokens) if biz_tokens else 0.0
    if require_biz_match and biz_tokens and overlap < 0.5:
        return None

    role_text = dm
    is_former = 1 if _FORMER_RE.search(role_text) else 0
    has_priority_role = 1 if _PRIORITY_ROLE_RE.search(role_text) else 0
    return (1 - is_former, round(overlap, 3), has_priority_role, len(snippet), dm, li_url)


def _pick_best_result(
    items: list[dict[str, str]],
    *,
    business_name: str = "",
    require_biz_match: bool = False,
) -> tuple[str | None, str | None]:
    scored = []
    for item in items:
        s = _score_candidate(
            item, business_name=business_name, require_biz_match=require_biz_match
        )
        if s is not None:
            scored.append(s)
    if not scored:
        return None, None
    scored.sort(key=lambda t: (t[0], t[1], t[2], t[3]), reverse=True)
    _, _, _, _, dm, li_url = scored[0]
    return dm, li_url


def _search_serper(query: str, api_key: str, client: httpx.Client) -> list[dict[str, str]]:
    resp = client.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json={"q": query, "num": 5},
    )
    resp.raise_for_status()
    organic = resp.json().get("organic") or []
    return [
        {
            "title": str(o.get("title") or ""),
            "link": str(o.get("link") or ""),
            "snippet": str(o.get("snippet") or ""),
        }
        for o in organic
    ]


def _search_brave(query: str, api_key: str, client: httpx.Client) -> list[dict[str, str]]:
    resp = client.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
        params={"q": query, "count": 5},
    )
    resp.raise_for_status()
    results = (resp.json().get("web") or {}).get("results") or []
    return [
        {
            "title": str(r.get("title") or ""),
            "link": str(r.get("url") or ""),
            "snippet": str(r.get("description") or ""),
        }
        for r in results
    ]


def _search_serpapi(query: str, api_key: str, client: httpx.Client) -> list[dict[str, str]]:
    resp = client.get(
        "https://serpapi.com/search.json",
        params={"q": query, "engine": "google", "num": 5, "api_key": api_key},
    )
    resp.raise_for_status()
    organic = resp.json().get("organic_results") or []
    return [
        {
            "title": str(o.get("title") or ""),
            "link": str(o.get("link") or ""),
            "snippet": str(o.get("snippet") or ""),
        }
        for o in organic
    ]


def search_decision_maker(
    *,
    business_name: str,
    city: str | None = None,
    provider: str = "auto",
    titles: str | None = None,
    api_keys: dict[str, str | None] | None = None,
    client: httpx.Client | None = None,
) -> XRayResult:
    biz = _sanitize_query_term(business_name)
    if not biz:
        return XRayResult(
            found=False,
            provider=provider or "auto",
            query="",
            summary="Missing business name for X-Ray search",
        )

    keys: dict[str, str | None] = api_keys or {}
    req_provider = (provider or "auto").strip().lower()
    order = (
        [req_provider]
        if req_provider in {"serper", "brave", "serpapi"}
        else ["serper", "brave", "serpapi"]
    )
    key_map = {"serper": "serperApiKey", "brave": "braveSearchApiKey", "serpapi": "serpapiApiKey"}
    configured = [
        (cand, (keys.get(cand) or keys.get(key_map[cand]) or "").strip())
        for cand in order
        if (keys.get(cand) or keys.get(key_map[cand]) or "").strip()
    ]

    query = build_xray_query(biz, city=city, titles=titles)
    if not configured:
        return XRayResult(
            found=False,
            provider=req_provider,
            query=query,
            summary="No Search X-Ray API key configured (Serper / Brave / SerpAPI)",
        )

    fn_map: dict[str, Any] = {
        "serper": _search_serper,
        "brave": _search_brave,
        "serpapi": _search_serpapi,
    }
    errors: list[str] = []

    def _run_with(http: httpx.Client) -> XRayResult:
        for prov, api_key in configured:
            try:
                items = fn_map[prov](query, api_key, http)
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response is not None else 0
                safe_msg = redact_query_secrets(str(exc))
                if status_code == 429:
                    retry_after = _parse_retry_after_s(exc.response)
                    hint = f", retry after {retry_after}s" if retry_after else ""
                    logger.warning(
                        "X-Ray search rate limited (%s HTTP 429%s)", prov, hint
                    )
                    errors.append(f"{prov}: rate limited (HTTP 429{hint})")
                    # Avoid hammering the remaining providers/queries on 429 storms
                    break
                logger.warning("X-Ray search failed for %s: %s", prov, safe_msg)
                errors.append(f"{prov}: {safe_msg}")
                continue
            except Exception as exc:  # noqa: BLE001
                safe_msg = redact_query_secrets(str(exc))
                logger.warning("X-Ray search failed for %s: %s", prov, safe_msg)
                errors.append(f"{prov}: {safe_msg}")
                continue

            dm, li_url = _pick_best_result(items, business_name=biz, require_biz_match=False)
            if dm and li_url:
                return XRayResult(
                    found=True,
                    provider=prov,
                    decision_maker=dm,
                    linkedin_url=li_url,
                    query=query,
                    summary=f"Found via {prov}: {dm}",
                )

            # Retry once without city if business name is distinctive (>= 2 tokens)
            if city and city.strip() and len(_name_tokens(biz)) >= 2:
                broad_q = build_xray_query(biz, city=None, titles=titles)
                try:
                    broad_items = fn_map[prov](broad_q, api_key, http)
                except httpx.HTTPStatusError as exc:
                    status_code = exc.response.status_code if exc.response is not None else 0
                    safe_msg = redact_query_secrets(str(exc))
                    if status_code == 429:
                        retry_after = _parse_retry_after_s(exc.response)
                        hint = f", retry after {retry_after}s" if retry_after else ""
                        errors.append(f"{prov}: rate limited (HTTP 429{hint})")
                        break
                    errors.append(f"{prov}: {safe_msg}")
                    continue
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{prov}: {redact_query_secrets(str(exc))}")
                    continue
                dm, li_url = _pick_best_result(
                    broad_items, business_name=biz, require_biz_match=True
                )
                if dm and li_url:
                    return XRayResult(
                        found=True,
                        provider=prov,
                        decision_maker=dm,
                        linkedin_url=li_url,
                        query=broad_q,
                        summary=f"Found via {prov} (city-relaxed): {dm}",
                    )

        if errors and len(errors) == len(configured):
            return XRayResult(
                found=False,
                provider=configured[-1][0],
                query=query,
                summary=f"Search X-Ray error: {'; '.join(errors)[:240]}",
            )
        tried = ", ".join(p for p, _ in configured)
        return XRayResult(
            found=False,
            provider=configured[-1][0],
            query=query,
            summary=f"No public LinkedIn match via {tried}",
        )

    if client is not None:
        return _run_with(client)
    with httpx.Client(timeout=12.0) as own:
        return _run_with(own)
