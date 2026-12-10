"""Free official business registry lookups: US NPPES, UK Companies House, OpenCorporates."""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_HEALTHCARE_TERMS = (
    "doctor",
    "dentist",
    "dental",
    "clinic",
    "medical",
    "health",
    "chiro",
    "optom",
    "ortho",
    "physician",
    "therapy",
    "therapist",
    "pharmacy",
    "vet",
    "veterinary",
    "urgent care",
    "dermat",
    "pediatric",
    "surgery",
    "hospital",
)

_UK_TOKENS = {"gb", "uk", "united kingdom", "england", "scotland", "wales", "northern ireland"}


@dataclass(slots=True)
class RegistryLookupResult:
    registry: str
    found: bool
    decision_maker: str | None = None
    title: str | None = None
    phone: str | None = None
    company_number: str | None = None
    summary: str = ""


def choose_registry(
    *,
    mode: str,
    country: str | None,
    category: str | None,
) -> str:
    m = (mode or "auto").strip().lower()
    if m in {"nppes", "companies_house", "opencorporates"}:
        return m
    c = (country or "").strip().lower()
    cat = (category or "").strip().lower()
    if c in _UK_TOKENS:
        return "companies_house"
    if any(term in cat for term in _HEALTHCARE_TERMS) and (
        not c or c in {"us", "usa", "united states", "united states of america"}
    ):
        return "nppes"
    return "opencorporates"


def _fmt_person(first: str | None, last: str | None, title: str | None = None) -> str:
    name = " ".join(p.strip().title() for p in (first or "", last or "") if p and p.strip())
    if not name:
        return ""
    if title and title.strip():
        return f"{name}, {title.strip().title()}"
    return name


def lookup_nppes(
    *,
    business_name: str,
    city: str | None = None,
    state: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """US CMS NPPES Healthcare Registry API v2.1 (free, no API key required)."""
    params: dict[str, str] = {
        "version": "2.1",
        "organization_name": business_name.strip(),
        "limit": "5",
    }
    if city:
        params["city"] = city.strip()
    if state and len(state.strip()) == 2:
        params["state"] = state.strip().upper()

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get("https://npiregistry.cms.hhs.gov/api/", params=params)
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="nppes", found=False, summary=f"NPPES HTTP {resp.status_code}"
            )
        results = resp.json().get("results") or []
        if not results:
            return RegistryLookupResult(
                registry="nppes", found=False, summary="No matching NPPES record"
            )
        rec = results[0]
        basic = rec.get("basic") or {}
        dm = _fmt_person(
            basic.get("authorized_official_first_name") or basic.get("first_name"),
            basic.get("authorized_official_last_name") or basic.get("last_name"),
            basic.get("authorized_official_title_or_position") or basic.get("credential"),
        )
        phone = basic.get("authorized_official_telephone_number")
        if not phone:
            addrs = rec.get("addresses") or []
            if addrs:
                phone = addrs[0].get("telephone_number")
        npi = str(rec.get("number") or "")
        return RegistryLookupResult(
            registry="nppes",
            found=bool(dm or phone),
            decision_maker=dm or None,
            title=basic.get("authorized_official_title_or_position"),
            phone=phone,
            company_number=npi or None,
            summary=f"NPPES match ({npi}): {dm or 'no official listed'}",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        logger.warning("NPPES lookup failed", exc_info=True)
        return RegistryLookupResult(registry="nppes", found=False, summary=f"NPPES error: {exc}")


def lookup_companies_house(
    *,
    business_name: str,
    api_key: str | None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """UK Companies House REST API (free API key via HTTP Basic auth)."""
    if not api_key:
        return RegistryLookupResult(
            registry="companies_house",
            found=False,
            summary="Companies House API key not configured",
        )
    auth_b64 = base64.b64encode(f"{api_key}:".encode()).decode("ascii")
    headers = {"Authorization": f"Basic {auth_b64}"}
    base = "https://api.company-information.service.gov.uk"

    def _run(c: httpx.Client) -> RegistryLookupResult:
        s_resp = c.get(
            f"{base}/search/companies",
            params={"q": business_name, "items_per_page": 3},
            headers=headers,
        )
        if s_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="companies_house",
                found=False,
                summary=f"Companies House HTTP {s_resp.status_code}",
            )
        items = s_resp.json().get("items") or []
        if not items:
            return RegistryLookupResult(
                registry="companies_house", found=False, summary="No UK company match"
            )
        company_number = str(items[0].get("company_number") or "")
        if not company_number:
            return RegistryLookupResult(
                registry="companies_house", found=False, summary="Missing company number"
            )
        o_resp = c.get(f"{base}/company/{company_number}/officers", headers=headers)
        if o_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="companies_house",
                found=False,
                company_number=company_number,
                summary=f"Officers fetch HTTP {o_resp.status_code}",
            )
        officers = o_resp.json().get("items") or []
        active = [o for o in officers if not o.get("resigned_on")]
        chosen = active[0] if active else (officers[0] if officers else None)
        if not chosen:
            return RegistryLookupResult(
                registry="companies_house",
                found=False,
                company_number=company_number,
                summary="Company found, no officers listed",
            )
        raw_name = str(chosen.get("name") or "")
        # Companies House formats names as "SURNAME, First Middle"
        if "," in raw_name:
            surname, rest = raw_name.split(",", 1)
            display_name = f"{rest.strip().title()} {surname.strip().title()}".strip()
        else:
            display_name = raw_name.title()
        role = str(chosen.get("officer_role") or "director").replace("-", " ").title()
        return RegistryLookupResult(
            registry="companies_house",
            found=True,
            decision_maker=f"{display_name}, {role}",
            title=role,
            company_number=company_number,
            summary=f"Companies House ({company_number}): {display_name}, {role}",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Companies House lookup failed", exc_info=True)
        return RegistryLookupResult(
            registry="companies_house", found=False, summary=f"Companies House error: {exc}"
        )


def lookup_opencorporates(
    *,
    business_name: str,
    country: str | None = None,
    api_key: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """OpenCorporates public company search API (optional API key)."""
    params: dict[str, Any] = {"q": business_name.strip(), "per_page": 3}
    if api_key:
        params["api_token"] = api_key
    if country:
        code = country.strip().lower()
        if len(code) == 2:
            params["jurisdiction_code"] = code

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get("https://api.opencorporates.com/v0.4/companies/search", params=params)
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="opencorporates",
                found=False,
                summary=f"OpenCorporates HTTP {resp.status_code}",
            )
        companies = (resp.json().get("results") or {}).get("companies") or []
        if not companies:
            return RegistryLookupResult(
                registry="opencorporates", found=False, summary="No OpenCorporates match"
            )
        comp = (companies[0] or {}).get("company") or {}
        agent = str(comp.get("agent_name") or "").strip()
        num = str(comp.get("company_number") or "")
        officers = comp.get("officers") or []
        dm = None
        title = None
        if officers:
            first_off = (officers[0] or {}).get("officer") or {}
            name = str(first_off.get("name") or "").strip().title()
            title = str(first_off.get("position") or "").strip().title() or None
            dm = f"{name}, {title}" if name and title else name or None
        elif agent and "registered agent" not in agent.lower():
            dm = agent.title()
        return RegistryLookupResult(
            registry="opencorporates",
            found=bool(dm),
            decision_maker=dm,
            title=title,
            company_number=num or None,
            summary=(
                f"OpenCorporates ({num}): {dm}"
                if dm
                else f"OpenCorporates match ({num}), no named officer"
            ),
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        logger.warning("OpenCorporates lookup failed", exc_info=True)
        return RegistryLookupResult(
            registry="opencorporates", found=False, summary=f"OpenCorporates error: {exc}"
        )


def lookup_registry(
    *,
    mode: str,
    business_name: str,
    city: str | None = None,
    state: str | None = None,
    country: str | None = None,
    category: str | None = None,
    companies_house_api_key: str | None = None,
    opencorporates_api_key: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    chosen = choose_registry(mode=mode, country=country, category=category)
    if chosen == "nppes":
        return lookup_nppes(business_name=business_name, city=city, state=state, client=client)
    if chosen == "companies_house":
        return lookup_companies_house(
            business_name=business_name, api_key=companies_house_api_key, client=client
        )
    return lookup_opencorporates(
        business_name=business_name,
        country=country,
        api_key=opencorporates_api_key,
        client=client,
    )
