"""Clean and normalize lead fields so outreach tokens read naturally."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from app.db.models.result import Result

_LEGAL_SUFFIX_RE = re.compile(
    r",?\s*\b(llc|l\.l\.c\.|inc\.?|incorporated|ltd\.?|limited|corp\.?|corporation|"
    r"pllc|llp|co\.?|company|group|holdings)\b\.?\s*$",
    re.IGNORECASE,
)
_PIPE_NOISE_RE = re.compile(r"\s*[|•—–].*$")
_MULTI_SPACE_RE = re.compile(r"\s+")
_DIGITS_RE = re.compile(r"\D+")


def clean_business_name(name: str | None) -> str | None:
    if not name:
        return name
    out = _PIPE_NOISE_RE.sub("", name).strip()
    out = _LEGAL_SUFFIX_RE.sub("", out).strip(" ,.-")
    out = _MULTI_SPACE_RE.sub(" ", out).strip()
    return out or name.strip()


def clean_city(city: str | None) -> str | None:
    if not city:
        return city
    cleaned = _MULTI_SPACE_RE.sub(" ", city.strip())
    return cleaned.title() if cleaned.isupper() or cleaned.islower() else cleaned


def clean_website(website: str | None) -> str | None:
    if not website:
        return website
    raw = website.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = f"https://{raw}"
    parts = urlsplit(raw)
    if not parts.netloc:
        return website.strip()
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def clean_phone(phone: str | None) -> str | None:
    if not phone:
        return phone
    first = phone.split(",")[0].strip()
    digits = _DIGITS_RE.sub("", first)
    if len(digits) == 10:
        return f"+1 ({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+1 ({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
    if len(digits) >= 7:
        return f"+{digits}"
    return first


def apply_clean_data(
    result: Result,
    *,
    strip_legal_suffixes: bool = True,
    title_case_city: bool = True,
    normalize_website: bool = True,
    normalize_phones: bool = True,
) -> list[str]:
    changes: list[str] = []
    if strip_legal_suffixes and result.name:
        cleaned = clean_business_name(result.name)
        if cleaned and cleaned != result.name:
            result.name = cleaned
            changes.append("name")
    if title_case_city and result.city:
        cleaned = clean_city(result.city)
        if cleaned and cleaned != result.city:
            result.city = cleaned
            changes.append("city")
    if normalize_website and result.website:
        cleaned = clean_website(result.website)
        if cleaned and cleaned != result.website:
            result.website = cleaned
            changes.append("website")
    if normalize_phones and result.phone:
        cleaned = clean_phone(result.phone)
        if cleaned and cleaned != result.phone:
            result.phone = cleaned
            changes.append("phone")
    return changes
