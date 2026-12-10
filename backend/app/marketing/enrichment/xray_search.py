"""Public Search 'X-Ray' decision-maker lookup via official Search APIs.

Queries Serper.dev, Brave Search API, or SerpAPI for public indexed LinkedIn
profile snippets matching `"<business>" "<city>" (owner OR founder OR CEO)
site:linkedin.com/in` — never accesses LinkedIn directly.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_TITLE_SPLIT_RE = re.compile(r"\s*[-–—|·]\s*")
_DEFAULT_TITLES = "owner OR founder OR CEO OR president OR partner"


@dataclass(slots=True)
class XRayResult:
    found: bool
    provider: str
    decision_maker: str | None = None
    linkedin_url: str | None = None
    query: str = ""
    summary: str = ""


def build_xray_query(
    business_name: str,
    city: str | None = None,
    titles: str | None = None,
    site: str = "linkedin.com/in",
) -> str:
    biz = (business_name or "").strip()
    role_clause = (titles or _DEFAULT_TITLES).strip()
    parts = [f'"{biz}"']
    if city and city.strip():
        parts.append(f'"{city.strip()}"')
    parts.append(f"({role_clause})")
    if site and site.strip():
        parts.append(f"site:{site.strip()}")
    return " ".join(parts)


def parse_linkedin_snippet(title: str, url: str) -> tuple[str | None, str | None]:
    """Parse `'Sarah Jenkins - Owner at Acme | LinkedIn'` -> `('Sarah Jenkins, Owner', url)`."""
    if not title or "linkedin.com/in/" not in (url or "").lower():
        return None, None
    cleaned = re.sub(r"\s*\|\s*linkedin.*$", "", title, flags=re.IGNORECASE).strip()
    parts = [p.strip() for p in _TITLE_SPLIT_RE.split(cleaned) if p.strip()]
    if not parts:
        return None, None
    person = parts[0]
    # Basic sanity check: looks like a person name (2-4 words, mostly letters)
    words = person.split()
    if len(words) < 2 or len(words) > 4:
        return None, None
    if any(ch.isdigit() for ch in person):
        return None, None
    role = parts[1] if len(parts) > 1 else ""
    dm = f"{person}, {role}" if role else person
    return dm[:250], url.split("?", 1)[0][:500]


def _pick_best_result(items: list[dict[str, str]]) -> tuple[str | None, str | None]:
    for item in items:
        dm, li_url = parse_linkedin_snippet(item.get("title", ""), item.get("link", ""))
        if dm and li_url:
            return dm, li_url
    return None, None


def _search_serper(query: str, api_key: str, client: httpx.Client) -> list[dict[str, str]]:
    resp = client.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json={"q": query, "num": 5},
    )
    resp.raise_for_status()
    organic = resp.json().get("organic") or []
    return [
        {"title": str(o.get("title") or ""), "link": str(o.get("link") or "")}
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
        {"title": str(r.get("title") or ""), "link": str(r.get("url") or "")}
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
        {"title": str(o.get("title") or ""), "link": str(o.get("link") or "")}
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
    keys: dict[str, str | None] = api_keys or {}
    order = (
        [provider.lower()]
        if provider and provider.lower() in {"serper", "brave", "serpapi"}
        else ["serper", "brave", "serpapi"]
    )
    chosen_provider: str | None = None
    chosen_key: str | None = None
    key_map = {"serper": "serperApiKey", "brave": "braveSearchApiKey", "serpapi": "serpapiApiKey"}
    for cand in order:
        k = keys.get(cand) or keys.get(key_map[cand])
        if k:
            chosen_provider = cand
            chosen_key = k
            break

    query = build_xray_query(business_name, city=city, titles=titles)
    if not chosen_provider or not chosen_key:
        return XRayResult(
            found=False,
            provider=provider or "auto",
            query=query,
            summary="No Search X-Ray API key configured (Serper / Brave / SerpAPI)",
        )

    fn_map: dict[str, Any] = {
        "serper": _search_serper,
        "brave": _search_brave,
        "serpapi": _search_serpapi,
    }
    try:
        if client is not None:
            items = fn_map[chosen_provider](query, chosen_key, client)
        else:
            with httpx.Client(timeout=12.0) as own:
                items = fn_map[chosen_provider](query, chosen_key, own)
    except Exception as exc:  # noqa: BLE001
        logger.warning("X-Ray search failed", exc_info=True, extra={"provider": chosen_provider})
        return XRayResult(
            found=False,
            provider=chosen_provider,
            query=query,
            summary=f"{chosen_provider} search error: {exc}",
        )

    dm, li_url = _pick_best_result(items)
    if not dm:
        return XRayResult(
            found=False,
            provider=chosen_provider,
            query=query,
            summary=f"No public LinkedIn match via {chosen_provider}",
        )
    return XRayResult(
        found=True,
        provider=chosen_provider,
        decision_maker=dm,
        linkedin_url=li_url,
        query=query,
        summary=f"Found via {chosen_provider}: {dm}",
    )
