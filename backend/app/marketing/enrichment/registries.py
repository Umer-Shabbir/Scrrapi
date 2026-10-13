"""Public & free official business registry lookups worldwide.

Zero-key registries:
- `nppes`: US CMS NPPES Healthcare Registry API v2.1 (DM + phone + NPI)
- `france_rne`: French Gov API Recherche d'Entreprises / Sirene+RNE (`dirigeants`)
- `norway_brreg`: Norwegian Brønnøysundregistrene (`rollegrupper` / CEO / board)
- `denmark_cvr`: Danish CVR API via cvrapi.dk (`owners`, phone, email)
- `propublica_nonprofit`: US IRS EO/990 via ProPublica Nonprofit Explorer v2 (EIN + careof)
- `gleif`: Global LEI Foundation API v1 (global active entity verification)

Free-key registries:
- `companies_house`: UK Companies House REST API (active human directors)
- `nz_nzbn`: New Zealand Business Number v5 API (active human directors)
- `au_abn`: Australian Business Register ABN Lookup JSON API (ABN + legal name)
- `opencorporates`: OpenCorporates public API (optional key, global fallback)
"""

from __future__ import annotations

import base64
import json
import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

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

_NONPROFIT_TERMS = (
    "nonprofit",
    "non-profit",
    "charity",
    "charitable",
    "foundation",
    "church",
    "ministry",
    "501(c)",
    "association",
    "museum",
    "library",
    "food bank",
    "shelter",
)

_UK_TOKENS = {"gb", "uk", "united kingdom", "england", "scotland", "wales", "northern ireland"}
_US_TOKENS = {"us", "usa", "u.s.", "u.s.a.", "united states", "united states of america"}
_FR_TOKENS = {"fr", "fra", "france"}
_NO_TOKENS = {"no", "nor", "norway", "norge"}
_DK_TOKENS = {"dk", "dnk", "denmark", "danmark"}
_NZ_TOKENS = {"nz", "nzl", "new zealand"}
_AU_TOKENS = {"au", "aus", "australia"}

_COUNTRY_ALIASES: dict[str, str] = {
    "uk": "gb",
    "gb": "gb",
    "united kingdom": "gb",
    "england": "gb",
    "scotland": "gb",
    "wales": "gb",
    "northern ireland": "gb",
    "us": "us",
    "usa": "us",
    "u.s.": "us",
    "u.s.a.": "us",
    "united states": "us",
    "united states of america": "us",
    "fr": "fr",
    "fra": "fr",
    "france": "fr",
    "no": "no",
    "nor": "no",
    "norway": "no",
    "norge": "no",
    "dk": "dk",
    "dnk": "dk",
    "denmark": "dk",
    "danmark": "dk",
    "ca": "ca",
    "can": "ca",
    "canada": "ca",
    "au": "au",
    "aus": "au",
    "australia": "au",
    "de": "de",
    "germany": "de",
    "nl": "nl",
    "netherlands": "nl",
    "ie": "ie",
    "ireland": "ie",
    "nz": "nz",
    "nzl": "nz",
    "new zealand": "nz",
}

_US_STATE_ABBREVS: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}

_CORP_AGENT_MARKERS = (
    "registered agent",
    "ct corporation",
    "corporation service company",
    "csc global",
    "legalzoom",
    "incfile",
    "incorp services",
    "corporate creations",
    "northwest registered",
    "united states corporation agents",
    "cogency global",
    "paracorp",
    "national registered agents",
    "zenbusiness",
    "bizee",
    "harbor compliance",
)

_CORP_NAME_RE = re.compile(
    r"\b(ltd|limited|llp|llc|inc|incorporated|corp|corporation|plc|holdings|"
    r"nominees|secretarial|services|trust|group|sas|sarl|gmbh|aps|as|a/s)\b",
    re.IGNORECASE,
)
_NOISE_TOKENS = frozenset(
    {"the", "and", "of", "llc", "inc", "ltd", "limited", "corp", "co", "plc", "sas", "sarl"}
)
_WORD_RE = re.compile(r"[a-z0-9]+")
_JSONP_RE = re.compile(r"^[^(]+\((.*)\)\s*;?\s*$", re.DOTALL)
_SECRET_QUERY_RE = re.compile(
    r"([?&](?:api_key|api_token|api|key|guid)=)[^&\s'\"\]\)]+",
    re.IGNORECASE,
)
_MAX_REGISTRY_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap on registry/JSONP payloads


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

VALID_REGISTRY_MODES = (
    "auto",
    "nppes",
    "companies_house",
    "france_rne",
    "norway_brreg",
    "denmark_cvr",
    "propublica_nonprofit",
    "nz_nzbn",
    "au_abn",
    "gleif",
    "opencorporates",
)

_EXPLICIT_REGISTRIES = frozenset(VALID_REGISTRY_MODES) - {"auto"}


@dataclass(slots=True)
class RegistryLookupResult:
    registry: str
    found: bool
    decision_maker: str | None = None
    title: str | None = None
    phone: str | None = None
    email: str | None = None
    company_number: str | None = None
    summary: str = ""


def choose_registry(
    *,
    mode: str,
    country: str | None,
    category: str | None,
    nzbn_api_key: str | None = None,
    abr_guid: str | None = None,
) -> str:
    m = (mode or "auto").strip().lower()
    if m in _EXPLICIT_REGISTRIES:
        return m
    c = (country or "").strip().lower()
    cat = (category or "").strip().lower()
    if c in _UK_TOKENS:
        return "companies_house"
    if c in _FR_TOKENS:
        return "france_rne"
    if c in _NO_TOKENS:
        return "norway_brreg"
    if c in _DK_TOKENS:
        return "denmark_cvr"
    if c in _NZ_TOKENS and nzbn_api_key:
        return "nz_nzbn"
    if c in _AU_TOKENS and abr_guid:
        return "au_abn"
    if any(term in cat for term in _NONPROFIT_TERMS) and (not c or c in _US_TOKENS):
        return "propublica_nonprofit"
    if any(term in cat for term in _HEALTHCARE_TERMS) and (not c or c in _US_TOKENS):
        return "nppes"
    return "opencorporates"


def _normalize_us_state(state: str | None) -> str | None:
    if not state:
        return None
    s = state.strip()
    if len(s) == 2 and s.isalpha():
        return s.upper()
    return _US_STATE_ABBREVS.get(s.lower())


def _normalize_country_code(country: str | None) -> str | None:
    if not country:
        return None
    c = country.strip().lower()
    if c in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[c]
    if len(c) == 2 and c.isalpha():
        return c
    return None


def _name_tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {t for t in _WORD_RE.findall(text.lower()) if t not in _NOISE_TOKENS and len(t) > 1}


def _name_score(target: str, candidate: str) -> float:
    t_tokens = _name_tokens(target)
    c_tokens = _name_tokens(candidate)
    if not t_tokens or not c_tokens:
        return 0.0
    overlap = len(t_tokens & c_tokens)
    return overlap / max(len(t_tokens), len(c_tokens))


def _is_corporate_agent(name: str | None) -> bool:
    if not name:
        return True
    low = name.strip().lower()
    if not low:
        return True
    if any(marker in low for marker in _CORP_AGENT_MARKERS):
        return True
    return bool(_CORP_NAME_RE.search(low))


def _fmt_person(first: str | None, last: str | None, title: str | None = None) -> str:
    name = " ".join(p.strip().title() for p in (first or "", last or "") if p and p.strip())
    if not name:
        return ""
    if title and title.strip():
        return f"{name}, {title.strip().title()}"
    return name


def _http_error_label(
    registry_label: str, status_code: int, resp: httpx.Response | None = None
) -> str:
    if status_code == 429:
        retry_after = _parse_retry_after_s(resp)
        if retry_after is not None:
            return f"{registry_label} rate limited (HTTP 429, retry after {retry_after}s)"
        return f"{registry_label} rate limited (HTTP 429)"
    if status_code in {401, 403}:
        return f"{registry_label} unauthorized (HTTP {status_code})"
    return f"{registry_label} HTTP {status_code}"


def _parse_jsonp(text: str) -> dict[str, Any]:
    if len(text) > _MAX_REGISTRY_BODY_BYTES:
        return {}
    raw = text.strip()
    if raw.startswith("{"):
        return json.loads(raw)
    match = _JSONP_RE.match(raw)
    if match:
        return json.loads(match.group(1))
    return {}


# --------------------------------------------------------------------------- #
# 1. US NPPES Healthcare Registry (Free, No Key)
# --------------------------------------------------------------------------- #


def lookup_nppes(
    *,
    business_name: str,
    city: str | None = None,
    state: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """US CMS NPPES Healthcare Registry API v2.1 (free, no API key required)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="nppes", found=False, summary="Missing business name for NPPES lookup"
        )
    params: dict[str, str] = {
        "version": "2.1",
        "organization_name": biz,
        "limit": "5",
    }
    if city and city.strip():
        params["city"] = city.strip()
    state_code = _normalize_us_state(state)
    if state_code:
        params["state"] = state_code

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get("https://npiregistry.cms.hhs.gov/api/", params=params)
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="nppes", found=False, summary=_http_error_label("NPPES", resp.status_code)
            )
        results = resp.json().get("results") or []
        if not results:
            return RegistryLookupResult(
                registry="nppes", found=False, summary="No matching NPPES record"
            )

        def _rank(rec: dict[str, Any]) -> tuple[float, int]:
            basic = rec.get("basic") or {}
            org = str(basic.get("organization_name") or "")
            has_official = (
                1
                if (
                    basic.get("authorized_official_first_name")
                    or basic.get("authorized_official_last_name")
                    or basic.get("first_name")
                    or basic.get("last_name")
                )
                else 0
            )
            return (_name_score(biz, org), has_official)

        rec = max(results, key=_rank)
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
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("NPPES lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="nppes", found=False, summary=f"NPPES error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 2. UK Companies House (Free API Key)
# --------------------------------------------------------------------------- #


def _officer_priority(officer: dict[str, Any]) -> tuple[int, int]:
    """Rank active human directors/owners ahead of corporate officers or secretaries."""
    role = str(officer.get("officer_role") or "").lower()
    name = str(officer.get("name") or "")
    is_corp = "corporate" in role or bool(_CORP_NAME_RE.search(name))
    if is_corp:
        return (0, 0)
    if any(r in role for r in ("director", "designated-member", "managing", "partner", "owner")):
        return (2, 1)
    if "secretary" in role:
        return (1, 0)
    return (1, 1)


def lookup_companies_house(
    *,
    business_name: str,
    api_key: str | None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """UK Companies House REST API (free API key via HTTP Basic auth)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="companies_house",
            found=False,
            summary="Missing business name for Companies House lookup",
        )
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
            params={"q": biz, "items_per_page": 5},
            headers=headers,
        )
        if s_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="companies_house",
                found=False,
                summary=_http_error_label("Companies House", s_resp.status_code),
            )
        items = s_resp.json().get("items") or []
        if not items:
            return RegistryLookupResult(
                registry="companies_house", found=False, summary="No UK company match"
            )

        def _comp_rank(item: dict[str, Any]) -> tuple[int, float]:
            status = str(item.get("company_status") or "").lower()
            is_active = 1 if status in {"", "active"} else 0
            return (is_active, _name_score(biz, str(item.get("title") or "")))

        best = max(items, key=_comp_rank)
        company_number = str(best.get("company_number") or "")
        if not company_number:
            return RegistryLookupResult(
                registry="companies_house", found=False, summary="Missing company number"
            )
        o_resp = c.get(f"{base}/company/{quote(company_number, safe='')}/officers", headers=headers)
        if o_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="companies_house",
                found=False,
                company_number=company_number,
                summary=_http_error_label("Companies House officers", o_resp.status_code, o_resp),
            )
        officers = o_resp.json().get("items") or []
        active = [o for o in officers if not o.get("resigned_on")]
        if not active:
            return RegistryLookupResult(
                registry="companies_house",
                found=False,
                company_number=company_number,
                summary="Company found, no active officers listed",
            )
        human_active = [
            o
            for o in active
            if "corporate" not in str(o.get("officer_role") or "").lower()
            and not _CORP_NAME_RE.search(str(o.get("name") or ""))
        ]
        if not human_active:
            return RegistryLookupResult(
                registry="companies_house",
                found=False,
                company_number=company_number,
                summary="Company found, only corporate officers listed",
            )
        chosen = max(human_active, key=_officer_priority)
        raw_name = str(chosen.get("name") or "")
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
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("Companies House lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="companies_house", found=False, summary=f"Companies House error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 3. France RNE / Sirene (Free, No Key)
# --------------------------------------------------------------------------- #


def lookup_france_rne(
    *,
    business_name: str,
    city: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """French Gov API Recherche d'Entreprises (Sirene + RNE, free, no key required)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="france_rne", found=False, summary="Missing business name for France RNE"
        )
    query = f"{biz} {city.strip()}" if city and city.strip() else biz
    params = {"q": query, "per_page": "5"}

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get("https://recherche-entreprises.api.gouv.fr/search", params=params)
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="france_rne",
                found=False,
                summary=_http_error_label("France RNE", resp.status_code),
            )
        results = resp.json().get("results") or []
        if not results:
            return RegistryLookupResult(
                registry="france_rne", found=False, summary="No French company match"
            )

        def _fr_rank(item: dict[str, Any]) -> tuple[int, float, int]:
            active = 1 if str(item.get("etat_administratif") or "").upper() in {"", "A"} else 0
            name = str(item.get("nom_complet") or item.get("nom_raison_sociale") or "")
            has_dir = 1 if (item.get("dirigeants") or []) else 0
            return (active, _name_score(biz, name), has_dir)

        comp = max(results, key=_fr_rank)
        siren = str(comp.get("siren") or "")
        for d in comp.get("dirigeants") or []:
            dtype = str(d.get("type_dirigeant") or "").lower()
            if dtype and "physique" not in dtype:
                continue
            nom = str(d.get("nom") or "").strip()
            prenoms = str(d.get("prenoms") or "").strip()
            if not nom or "protég" in nom.lower() or "proteg" in nom.lower():
                continue
            if "protég" in prenoms.lower() or "proteg" in prenoms.lower():
                continue
            first_given = prenoms.split()[0] if prenoms else ""
            qualite = str(d.get("qualite") or "").strip()
            dm = _fmt_person(first_given, nom, qualite or None)
            if dm:
                return RegistryLookupResult(
                    registry="france_rne",
                    found=True,
                    decision_maker=dm,
                    title=qualite or None,
                    company_number=siren or None,
                    summary=f"France RNE ({siren}): {dm}",
                )
        return RegistryLookupResult(
            registry="france_rne",
            found=False,
            company_number=siren or None,
            summary=f"France RNE match ({siren}), no public individual officer",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("France RNE lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="france_rne", found=False, summary=f"France RNE error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 4. Norway Brønnøysundregistrene / Brreg (Free, No Key)
# --------------------------------------------------------------------------- #


def lookup_norway_brreg(
    *,
    business_name: str,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """Norwegian Brønnøysund Register Centre Open API (free, no key required)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="norway_brreg", found=False, summary="Missing business name for Norway Brreg"
        )
    base = "https://data.brreg.no/enhetsregisteret/api/enheter"

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get(base, params={"navn": biz, "size": "5"})
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="norway_brreg",
                found=False,
                summary=_http_error_label("Norway Brreg", resp.status_code),
            )
        enheter = ((resp.json().get("_embedded") or {}).get("enheter")) or []
        if not enheter:
            return RegistryLookupResult(
                registry="norway_brreg", found=False, summary="No Norwegian company match"
            )

        def _no_rank(item: dict[str, Any]) -> tuple[int, float]:
            bankrupt = bool(item.get("konkurs") or item.get("underAvvikling"))
            return (0 if bankrupt else 1, _name_score(biz, str(item.get("navn") or "")))

        best = max(enheter, key=_no_rank)
        orgnr = str(best.get("organisasjonsnummer") or "")
        if not orgnr:
            return RegistryLookupResult(
                registry="norway_brreg", found=False, summary="Missing organization number"
            )
        r_resp = c.get(f"{base}/{quote(orgnr, safe='')}/roller")
        if r_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="norway_brreg",
                found=False,
                company_number=orgnr,
                summary=_http_error_label("Norway Brreg roles", r_resp.status_code, r_resp),
            )
        rollegrupper = r_resp.json().get("rollegrupper") or []
        candidates: list[tuple[int, str, str]] = []
        for grp in rollegrupper:
            grp_code = str((grp.get("type") or {}).get("kode") or "").upper()
            for role in grp.get("roller") or []:
                if role.get("fratraadt"):
                    continue
                person = role.get("person")
                if not isinstance(person, dict):
                    continue
                navn = person.get("navn") or {}
                first = str(navn.get("fornavn") or "").strip()
                last = str(navn.get("etternavn") or "").strip()
                if not first and not last:
                    continue
                role_info = role.get("type") or {}
                role_code = str(role_info.get("kode") or grp_code).upper()
                role_desc = str(role_info.get("beskrivelse") or role_code).strip()
                if role_code in {"DAGL", "DL"}:
                    prio = 3
                elif role_code in {"LEDE", "INNH"}:
                    prio = 2
                elif role_code in {"MEDL", "NEST"}:
                    prio = 1
                else:
                    prio = 0
                if prio == 0:
                    continue
                candidates.append((prio, _fmt_person(first, last, role_desc), role_desc))

        if not candidates:
            return RegistryLookupResult(
                registry="norway_brreg",
                found=False,
                company_number=orgnr,
                summary=f"Norway Brreg ({orgnr}): no active individual leader/board role",
            )
        candidates.sort(key=lambda t: -t[0])
        _, dm, title = candidates[0]
        return RegistryLookupResult(
            registry="norway_brreg",
            found=True,
            decision_maker=dm,
            title=title,
            company_number=orgnr,
            summary=f"Norway Brreg ({orgnr}): {dm}",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("Norway Brreg lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="norway_brreg", found=False, summary=f"Norway Brreg error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 5. Denmark CVR API via cvrapi.dk (Free Fair-Use, No Key)
# --------------------------------------------------------------------------- #


def lookup_denmark_cvr(
    *,
    business_name: str,
    country: str = "dk",
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """Denmark Central Business Register lookup via cvrapi.dk (owners, phone, email)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="denmark_cvr", found=False, summary="Missing business name for Denmark CVR"
        )
    cc = "no" if (country or "").strip().lower() in _NO_TOKENS else "dk"
    headers = {"User-Agent": "LeadGen-Automation/1.0"}

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get(
            "https://cvrapi.dk/api",
            params={"search": biz, "country": cc},
            headers=headers,
        )
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="denmark_cvr",
                found=False,
                summary=_http_error_label("Denmark CVR", resp.status_code),
            )
        data = resp.json()
        if not isinstance(data, dict) or data.get("error"):
            return RegistryLookupResult(
                registry="denmark_cvr",
                found=False,
                summary=str(data.get("message") or "No Denmark CVR match"),
            )
        if data.get("creditbankrupt") or data.get("enddate"):
            return RegistryLookupResult(
                registry="denmark_cvr", found=False, summary="Matched company is inactive/bankrupt"
            )
        vat = str(data.get("vat") or "")
        protected = bool(data.get("protected"))
        phone = None if protected else (str(data.get("phone") or "").strip() or None)
        email = None if protected else (str(data.get("email") or "").strip() or None)
        dm = None
        title = None
        for owner in data.get("owners") or []:
            o_name = str(owner.get("name") or "").strip()
            if not o_name or _is_corporate_agent(o_name):
                continue
            title = str(owner.get("type") or "").strip() or None
            dm = f"{o_name}, {title}" if title else o_name
            break
        found = bool(dm or phone or email)
        parts = [p for p in (dm, "phone" if phone else "", "email" if email else "") if p]
        return RegistryLookupResult(
            registry="denmark_cvr",
            found=found,
            decision_maker=dm,
            title=title,
            phone=phone,
            email=email,
            company_number=vat or None,
            summary=(
                f"Denmark CVR ({vat}): {', '.join(parts)}"
                if found
                else f"Denmark CVR match ({vat}), no public contact/owner"
            ),
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("Denmark CVR lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="denmark_cvr", found=False, summary=f"Denmark CVR error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 6. US Nonprofits via ProPublica Nonprofit Explorer v2 (Free, No Key)
# --------------------------------------------------------------------------- #


def lookup_propublica_nonprofit(
    *,
    business_name: str,
    state: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """US IRS EO/990 Nonprofit Explorer API v2 (free, no key required)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="propublica_nonprofit",
            found=False,
            summary="Missing organization name for ProPublica lookup",
        )
    params: dict[str, str] = {"q": biz}
    st = _normalize_us_state(state)
    if st:
        params["state[id]"] = st

    def _run(c: httpx.Client) -> RegistryLookupResult:
        s_resp = c.get(
            "https://projects.propublica.org/nonprofits/api/v2/search.json", params=params
        )
        if s_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="propublica_nonprofit",
                found=False,
                summary=_http_error_label("ProPublica", s_resp.status_code),
            )
        orgs = s_resp.json().get("organizations") or []
        if not orgs:
            return RegistryLookupResult(
                registry="propublica_nonprofit",
                found=False,
                summary="No matching US nonprofit record",
            )
        best = max(orgs[:10], key=lambda o: _name_score(biz, str(o.get("name") or "")))
        ein = str(best.get("ein") or "").strip()
        if not ein:
            return RegistryLookupResult(
                registry="propublica_nonprofit", found=False, summary="Missing EIN"
            )
        ein_q = quote(ein, safe="")
        d_resp = c.get(
            f"https://projects.propublica.org/nonprofits/api/v2/organizations/{ein_q}.json"
        )
        if d_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="propublica_nonprofit",
                found=False,
                company_number=ein,
                summary=_http_error_label("ProPublica org", d_resp.status_code, d_resp),
            )
        org = d_resp.json().get("organization") or {}
        careof = str(org.get("careof") or "").lstrip("%").strip()
        if careof and not _is_corporate_agent(careof):
            dm = careof.title()
            return RegistryLookupResult(
                registry="propublica_nonprofit",
                found=True,
                decision_maker=dm,
                title="Care Of Contact",
                company_number=ein,
                summary=f"IRS/ProPublica (EIN {ein}): {dm}",
            )
        return RegistryLookupResult(
            registry="propublica_nonprofit",
            found=False,
            company_number=ein,
            summary=f"IRS/ProPublica match (EIN {ein}), no named care-of contact",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("ProPublica nonprofit lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="propublica_nonprofit",
            found=False,
            summary=f"ProPublica error: {safe_msg}",
        )


# --------------------------------------------------------------------------- #
# 7. New Zealand NZBN v5 API (Free API Key)
# --------------------------------------------------------------------------- #


def lookup_nz_nzbn(
    *,
    business_name: str,
    api_key: str | None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """New Zealand Business Number v5 API (free subscription key from MBIE)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="nz_nzbn", found=False, summary="Missing business name for NZBN"
        )
    if not api_key:
        return RegistryLookupResult(
            registry="nz_nzbn", found=False, summary="NZBN API key not configured"
        )
    headers = {"Ocp-Apim-Subscription-Key": api_key, "Accept": "application/json"}
    base = "https://api.business.govt.nz/gateway/nzbn/v5/entities"

    def _run(c: httpx.Client) -> RegistryLookupResult:
        s_resp = c.get(base, params={"search-term": biz, "page-size": "5"}, headers=headers)
        if s_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="nz_nzbn",
                found=False,
                summary=_http_error_label("NZBN", s_resp.status_code),
            )
        items = s_resp.json().get("items") or []
        if not items:
            return RegistryLookupResult(
                registry="nz_nzbn", found=False, summary="No NZBN match"
            )

        def _nz_rank(item: dict[str, Any]) -> tuple[int, float]:
            status = str(item.get("entityStatusCode") or "").upper()
            active = 1 if status in {"", "REGISTERED", "ACTIVE"} else 0
            return (active, _name_score(biz, str(item.get("entityName") or "")))

        best = max(items, key=_nz_rank)
        nzbn = str(best.get("nzbn") or "")
        if not nzbn:
            return RegistryLookupResult(
                registry="nz_nzbn", found=False, summary="Missing NZBN number"
            )
        d_resp = c.get(f"{base}/{quote(nzbn, safe='')}", headers=headers)
        if d_resp.status_code >= 400:
            return RegistryLookupResult(
                registry="nz_nzbn",
                found=False,
                company_number=nzbn,
                summary=_http_error_label("NZBN detail", d_resp.status_code, d_resp),
            )
        detail = d_resp.json()
        for role in detail.get("roles") or []:
            if role.get("endDate"):
                continue
            r_person = role.get("rolePerson") or {}
            first = str(r_person.get("firstName") or "").strip()
            last = str(r_person.get("lastName") or "").strip()
            if not first and not last:
                continue
            role_type = str(role.get("roleType") or "Director").strip()
            dm = _fmt_person(first, last, role_type)
            return RegistryLookupResult(
                registry="nz_nzbn",
                found=True,
                decision_maker=dm,
                title=role_type.title(),
                company_number=nzbn,
                summary=f"NZBN ({nzbn}): {dm}",
            )
        return RegistryLookupResult(
            registry="nz_nzbn",
            found=False,
            company_number=nzbn,
            summary=f"NZBN match ({nzbn}), no active human role listed",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("NZBN lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="nz_nzbn", found=False, summary=f"NZBN error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 8. Australia ABR ABN Lookup (Free GUID)
# --------------------------------------------------------------------------- #


def lookup_au_abn(
    *,
    business_name: str,
    state: str | None = None,
    guid: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """Australian Business Register ABN Lookup JSON API (free GUID)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="au_abn", found=False, summary="Missing business name for Australia ABN"
        )
    if not guid:
        return RegistryLookupResult(
            registry="au_abn", found=False, summary="Australia ABR GUID not configured"
        )
    params = {"name": biz, "maxResults": "5", "guid": guid, "callback": "cb"}

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get("https://abr.business.gov.au/json/MatchingNames.aspx", params=params)
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="au_abn",
                found=False,
                summary=_http_error_label("Australia ABN", resp.status_code, resp),
            )
        raw_text = resp.text or ""
        if len(raw_text) > _MAX_REGISTRY_BODY_BYTES:
            return RegistryLookupResult(
                registry="au_abn",
                found=False,
                summary="Australia ABN response exceeded size limit",
            )
        payload = _parse_jsonp(raw_text)
        names = payload.get("Names") or []
        if not names:
            return RegistryLookupResult(
                registry="au_abn", found=False, summary="No Australian ABN match"
            )
        st_upper = (state or "").strip().upper()

        def _au_rank(item: dict[str, Any]) -> tuple[int, int, float]:
            current = 1 if item.get("IsCurrent") else 0
            st_match = 1 if (st_upper and str(item.get("State") or "").upper() == st_upper) else 0
            return (current, st_match, _name_score(biz, str(item.get("Name") or "")))

        best = max(names, key=_au_rank)
        abn = str(best.get("Abn") or "").strip()
        entity_name = str(best.get("Name") or "").strip()
        return RegistryLookupResult(
            registry="au_abn",
            found=False,  # ABN Lookup exposes ABN & entity status, not officer names
            company_number=abn or None,
            summary=f"Australia ABN match ({abn}): {entity_name} (no officer names in ABN API)",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("Australia ABN lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="au_abn", found=False, summary=f"Australia ABN error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 9. GLEIF Global LEI API (Free, No Key)
# --------------------------------------------------------------------------- #


def lookup_gleif(
    *,
    business_name: str,
    country: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """Global Legal Entity Identifier Foundation API v1 (free, no key required)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="gleif", found=False, summary="Missing business name for GLEIF lookup"
        )
    params: dict[str, str] = {
        "filter[entity.legalName]": biz,
        "page[size]": "5",
    }
    code = _normalize_country_code(country)
    if code:
        params["filter[entity.legalAddress.country]"] = code.upper()

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get(
            "https://api.gleif.org/api/v1/lei-records",
            params=params,
            headers={"Accept": "application/vnd.api+json"},
        )
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="gleif", found=False, summary=_http_error_label("GLEIF", resp.status_code)
            )
        records = resp.json().get("data") or []
        if not records:
            return RegistryLookupResult(
                registry="gleif", found=False, summary="No GLEIF LEI match"
            )

        def _gleif_rank(rec: dict[str, Any]) -> tuple[int, float]:
            entity = ((rec.get("attributes") or {}).get("entity")) or {}
            active = 1 if str(entity.get("status") or "").upper() in {"", "ACTIVE"} else 0
            lname = str((entity.get("legalName") or {}).get("name") or "")
            return (active, _name_score(biz, lname))

        best = max(records, key=_gleif_rank)
        attrs = best.get("attributes") or {}
        lei = str(attrs.get("lei") or "")
        entity = attrs.get("entity") or {}
        lname = str((entity.get("legalName") or {}).get("name") or "")
        return RegistryLookupResult(
            registry="gleif",
            found=False,  # LEI records verify legal entity identity, not personal officers
            company_number=lei or None,
            summary=f"GLEIF LEI match ({lei}): {lname} (entity verification only)",
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("GLEIF lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="gleif", found=False, summary=f"GLEIF error: {safe_msg}"
        )


# --------------------------------------------------------------------------- #
# 10. OpenCorporates (Optional Key, Global Fallback)
# --------------------------------------------------------------------------- #


def lookup_opencorporates(
    *,
    business_name: str,
    country: str | None = None,
    state: str | None = None,
    api_key: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    """OpenCorporates public company search API (optional API key)."""
    biz = (business_name or "").strip()
    if not biz:
        return RegistryLookupResult(
            registry="opencorporates",
            found=False,
            summary="Missing business name for OpenCorporates lookup",
        )
    params: dict[str, Any] = {"q": biz, "per_page": 5}
    if api_key:
        params["api_token"] = api_key
    code = _normalize_country_code(country)
    if code == "us":
        st = _normalize_us_state(state)
        params["jurisdiction_code"] = f"us_{st.lower()}" if st else "us"
    elif code:
        params["jurisdiction_code"] = code

    def _run(c: httpx.Client) -> RegistryLookupResult:
        resp = c.get("https://api.opencorporates.com/v0.4/companies/search", params=params)
        if resp.status_code >= 400:
            return RegistryLookupResult(
                registry="opencorporates",
                found=False,
                summary=_http_error_label("OpenCorporates", resp.status_code),
            )
        companies = (resp.json().get("results") or {}).get("companies") or []
        if not companies:
            return RegistryLookupResult(
                registry="opencorporates", found=False, summary="No OpenCorporates match"
            )

        def _oc_rank(entry: dict[str, Any]) -> tuple[int, float, int]:
            comp = (entry or {}).get("company") or {}
            active = 0 if comp.get("inactive") else 1
            score = _name_score(biz, str(comp.get("name") or ""))
            has_off = 1 if (comp.get("officers") or []) else 0
            return (active, score, has_off)

        comp = (max(companies, key=_oc_rank) or {}).get("company") or {}
        agent = str(comp.get("agent_name") or "").strip()
        num = str(comp.get("company_number") or "")
        officers = comp.get("officers") or []
        dm = None
        title = None
        for entry in officers:
            off = (entry or {}).get("officer") or {}
            if off.get("end_date"):
                continue
            off_name = str(off.get("name") or "").strip()
            if not off_name or _is_corporate_agent(off_name):
                continue
            name_t = off_name.title()
            title = str(off.get("position") or "").strip().title() or None
            dm = f"{name_t}, {title}" if title else name_t
            break
        if not dm and agent and not _is_corporate_agent(agent):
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
                else f"OpenCorporates match ({num}), no named human officer"
            ),
        )

    try:
        if client is not None:
            return _run(client)
        with httpx.Client(timeout=12.0) as own:
            return _run(own)
    except Exception as exc:  # noqa: BLE001
        safe_msg = redact_query_secrets(str(exc))
        logger.warning("OpenCorporates lookup failed: %s", safe_msg)
        return RegistryLookupResult(
            registry="opencorporates", found=False, summary=f"OpenCorporates error: {safe_msg}"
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
    nzbn_api_key: str | None = None,
    abr_guid: str | None = None,
    client: httpx.Client | None = None,
) -> RegistryLookupResult:
    chosen = choose_registry(
        mode=mode,
        country=country,
        category=category,
        nzbn_api_key=nzbn_api_key,
        abr_guid=abr_guid,
    )
    if not (business_name or "").strip():
        return RegistryLookupResult(
            registry=chosen,
            found=False,
            summary="Missing business name for registry lookup",
        )
    if chosen == "nppes":
        return lookup_nppes(business_name=business_name, city=city, state=state, client=client)
    if chosen == "companies_house":
        return lookup_companies_house(
            business_name=business_name, api_key=companies_house_api_key, client=client
        )
    if chosen == "france_rne":
        return lookup_france_rne(business_name=business_name, city=city, client=client)
    if chosen == "norway_brreg":
        return lookup_norway_brreg(business_name=business_name, client=client)
    if chosen == "denmark_cvr":
        return lookup_denmark_cvr(
            business_name=business_name, country=country or "dk", client=client
        )
    if chosen == "propublica_nonprofit":
        return lookup_propublica_nonprofit(business_name=business_name, state=state, client=client)
    if chosen == "nz_nzbn":
        return lookup_nz_nzbn(business_name=business_name, api_key=nzbn_api_key, client=client)
    if chosen == "au_abn":
        return lookup_au_abn(
            business_name=business_name, state=state, guid=abr_guid, client=client
        )
    if chosen == "gleif":
        return lookup_gleif(business_name=business_name, country=country, client=client)
    return lookup_opencorporates(
        business_name=business_name,
        country=country,
        state=state,
        api_key=opencorporates_api_key,
        client=client,
    )
