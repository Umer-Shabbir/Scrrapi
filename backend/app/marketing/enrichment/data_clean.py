"""Clean and normalize lead fields so outreach tokens read naturally.

Every transform is strictly idempotent, respects column length limits, avoids
silently dropping secondary contacts (phones/mobiles/emails), and avoids
corrupting non-US phone numbers or non-HTTP website strings.
"""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from email_validator import EmailNotValidError, validate_email

from app.db.models.result import EMAIL_COLUMN_CHARS, PHONE_COLUMN_CHARS, Result

_NAME_MAX_CHARS = 255
_CITY_MAX_CHARS = 255
_WEBSITE_MAX_CHARS = 500
_MOBILE_MAX_CHARS = 500

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_MULTI_SPACE_RE = re.compile(r"\s+")
_PIPE_NOISE_RE = re.compile(r"\s*[|•—–].*$")
_DIGITS_RE = re.compile(r"\D+")
_PHONE_SPLIT_RE = re.compile(r"[,;/]+")
_PHONE_EXT_RE = re.compile(r"\s*(?:ext\.?|extension|x)\s*(\d+)\s*$", re.IGNORECASE)
_EMAIL_SPLIT_RE = re.compile(r"[\s,;]+")

# Unambiguous trailing legal entity suffixes (intentionally avoids plain words
# like "Group" or "Company" that are frequently part of real brand names).
_LEGAL_SUFFIX_RE = re.compile(
    r"(?:,\s*|\s+)"
    r"(?:"
    r"p\.?\s*t\.?\s*y\.?\s+l\.?\s*t\.?\s*d\.?|"
    r"l\.?\s*l\.?\s*c\.?|"
    r"p\.?\s*l\.?\s*l\.?\s*c\.?|"
    r"l\.?\s*l\.?\s*p\.?|"
    r"p\.?\s*l\.?\s*c\.?|"
    r"l\.?\s*p\.?|"
    r"p\.?\s*c\.?|"
    r"p\.?\s*a\.?|"
    r"inc\.?|incorporated|"
    r"ltd\.?|limited|"
    r"corp\.?|corporation|"
    r"gmbh|sarl|sas|s\.r\.l\.?|s\.l\.?|b\.v\.?|n\.v\.?|s\.a\."
    r")\.?\s*$",
    re.IGNORECASE,
)
# Only strip trailing "Co." / "Co" when formatted with a comma or trailing period
# so names like "Acme Co-Op" stay intact.
_CO_SUFFIX_RE = re.compile(r"(?:,\s*co\.?|\s+co\.)\s*$", re.IGNORECASE)

_PRESERVED_ACRONYMS = frozenset(
    {
        "AI",
        "ATM",
        "AV",
        "BBQ",
        "BMW",
        "CEO",
        "CFO",
        "CPA",
        "CRM",
        "DDS",
        "DIY",
        "DMD",
        "ENT",
        "ER",
        "EU",
        "EV",
        "HR",
        "HVAC",
        "IT",
        "LA",
        "MD",
        "NYC",
        "PC",
        "PR",
        "RV",
        "SEO",
        "TV",
        "UK",
        "US",
        "USA",
        "VIP",
    }
)
_LOWER_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "by",
        "de",
        "del",
        "for",
        "in",
        "la",
        "of",
        "on",
        "or",
        "the",
        "to",
    }
)
_NANP_COUNTRIES = frozenset(
    {
        "",
        "us",
        "usa",
        "u.s.",
        "u.s.a.",
        "united states",
        "united states of america",
        "ca",
        "can",
        "canada",
        "pr",
        "puerto rico",
    }
)
_JUNK_VALUES = frozenset(
    {
        "n/a",
        "na",
        "none",
        "null",
        "nil",
        "-",
        "--",
        "unknown",
        "tbd",
        "no website",
        "no email",
        "no phone",
        "not available",
    }
)
_JUNK_EMAILS = frozenset(
    {
        "noemail@noemail.com",
        "example@example.com",
        "test@test.com",
        "user@domain.com",
        "your@email.com",
        "name@domain.com",
        "email@example.com",
    }
)
_ASSET_EXT_RE = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|ico|css|js)$", re.IGNORECASE)
_TRACKING_PARAM_PREFIXES = ("utm_", "hsa_", "mc_")
_TRACKING_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "msclkid",
        "dclid",
        "yclid",
        "igshid",
        "_ga",
        "_gl",
        "ref",
        "ref_src",
        "hsctatracking",
    }
)


def _normalize_text(value: str) -> str:
    cleaned = html.unescape(value)
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)
    cleaned = cleaned.replace("\u00a0", " ")
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def _smart_title_word(word: str, *, is_first: bool, keep_acronyms: bool) -> str:
    if not word:
        return word
    bare = re.sub(r"[^A-Za-z0-9]", "", word)
    if keep_acronyms and bare.upper() in _PRESERVED_ACRONYMS:
        return word.upper()
    lower = word.lower()
    if not is_first and lower in _LOWER_WORDS:
        return lower
    # Handle Irish/Scottish prefixes like McAllen / McDonald
    if lower.startswith("mc") and len(lower) > 3 and lower[2].isalpha():
        return "Mc" + lower[2].upper() + lower[3:]
    # Capitalize each hyphen/slash/apostrophe segment while preserving possessives ('s)
    parts = re.split(r"([-/'’])", lower)
    out: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out.append(part)
        elif not part:
            continue
        elif (
            idx >= 2
            and parts[idx - 1] in {"'", "’"}
            and part in {"s", "t", "re", "ve", "ll", "d"}
        ):
            out.append(part)
        else:
            out.append(part[0].upper() + part[1:])
    return "".join(out)


def _smart_title_case(text: str, *, keep_acronyms: bool = True) -> str:
    words = text.split(" ")
    return " ".join(
        _smart_title_word(w, is_first=(i == 0), keep_acronyms=keep_acronyms)
        for i, w in enumerate(words)
    )


def _is_nanp_country(country: str | None) -> bool:
    if not country:
        return True
    return _normalize_text(country).lower() in _NANP_COUNTRIES


def clean_business_name(name: str | None) -> str | None:
    if not name:
        return name
    raw = _normalize_text(name)
    if not raw or raw.lower() in _JUNK_VALUES:
        return None if raw.lower() in _JUNK_VALUES else name.strip()

    out = _PIPE_NOISE_RE.sub("", raw).strip()
    # Strip stacked trailing legal suffixes (e.g. "Acme Dental, P.C. LLC")
    for _ in range(4):
        prev = out
        stripped = _LEGAL_SUFFIX_RE.sub("", out)
        if stripped == out:
            stripped = _CO_SUFFIX_RE.sub("", out)
        stripped = stripped.strip(" ,.-")
        if stripped and stripped != prev:
            out = stripped
        else:
            break

    out = _MULTI_SPACE_RE.sub(" ", out).strip(" ,.-")
    if not out:
        out = raw

    # Fix shouting ALL-CAPS or all-lowercase names while preserving mixed-case brands
    alpha_chars = [c for c in out if c.isalpha()]
    if len(alpha_chars) >= 3 and (out.isupper() or out.islower()):
        out = _smart_title_case(out, keep_acronyms=True)

    return out[:_NAME_MAX_CHARS] or raw[:_NAME_MAX_CHARS]


def clean_city(city: str | None) -> str | None:
    if not city:
        return city
    cleaned = _normalize_text(city).strip(" ,;.")
    if not cleaned:
        return None
    if cleaned.lower() in _JUNK_VALUES:
        return None
    if cleaned.isupper() or cleaned.islower():
        cleaned = _smart_title_case(cleaned, keep_acronyms=False)
    return cleaned[:_CITY_MAX_CHARS]


def clean_website(website: str | None) -> str | None:
    if not website:
        return website
    raw = _normalize_text(website)
    if not raw or raw.lower() in _JUNK_VALUES:
        return None

    # Reject explicit non-HTTP(S) schemes like mailto:, tel:, javascript:, data:, ftp:
    if ":" in raw:
        maybe_scheme, rest = raw.split(":", 1)
        if maybe_scheme.isalpha() and not rest.startswith("//"):
            if maybe_scheme.lower() not in {"http", "https"}:
                return None
        elif maybe_scheme.isalpha() and maybe_scheme.lower() not in {"http", "https"}:
            return None

    if "://" not in raw:
        raw = f"https://{raw}"
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        return None

    host = (parts.hostname or "").lower().rstrip(".")
    if not host or "." not in host or " " in host:
        return None

    # Keep non-default ports only
    try:
        port = parts.port
    except ValueError:
        return None
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host

    # Collapse repeated slashes and trim trailing slash
    path = re.sub(r"/{2,}", "/", parts.path or "").rstrip("/")

    # Strip tracking query params only; keep meaningful functional query params
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
        and not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
    ]
    query = urlencode(kept_params, doseq=True) if kept_params else ""

    normalized = urlunsplit((scheme, netloc, path, query, ""))
    return normalized[:_WEBSITE_MAX_CHARS]


def _format_single_phone(
    raw_item: str, *, country: str | None = None
) -> tuple[str | None, str | None]:
    """Return `(formatted_phone, dedupe_digits_key)` for a single phone string."""
    item = _normalize_text(raw_item)
    if not item or item.lower() in _JUNK_VALUES:
        return None, None

    ext_suffix = ""
    ext_match = _PHONE_EXT_RE.search(item)
    if ext_match:
        ext_suffix = f" x{ext_match.group(1)}"
        item = item[: ext_match.start()].strip()

    has_plus = item.startswith("+") or item.startswith("00")
    digits = _DIGITS_RE.sub("", item)
    if has_plus and item.startswith("00") and digits.startswith("00"):
        digits = digits[2:]

    if len(digits) < 7 or len(set(digits)) == 1:
        return None, None

    is_nanp = _is_nanp_country(country)
    if is_nanp and len(digits) == 10 and not has_plus:
        formatted = f"+1 ({digits[:3]}) {digits[3:6]}-{digits[6:]}"
        return f"{formatted}{ext_suffix}", f"1{digits}{ext_suffix}"
    if len(digits) == 11 and digits.startswith("1") and (is_nanp or has_plus):
        formatted = f"+1 ({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
        return f"{formatted}{ext_suffix}", f"{digits}{ext_suffix}"
    return f"+{digits}{ext_suffix}", f"{digits}{ext_suffix}"


def clean_phone(phone: str | None, *, country: str | None = None) -> str | None:
    """Format a single phone string (kept for backwards compatibility)."""
    if not phone:
        return phone
    first = _PHONE_SPLIT_RE.split(phone)[0].strip()
    formatted, _key = _format_single_phone(first, country=country)
    return formatted


def clean_phones(
    raw: str | None,
    *,
    country: str | None = None,
    max_chars: int = PHONE_COLUMN_CHARS,
) -> str | None:
    """Format and deduplicate all comma/semicolon-separated phone numbers."""
    if not raw:
        return raw
    cleaned_list: list[str] = []
    seen_keys: set[str] = set()
    for part in _PHONE_SPLIT_RE.split(raw):
        formatted, key = _format_single_phone(part, country=country)
        if not formatted or not key or key in seen_keys:
            continue
        seen_keys.add(key)
        cleaned_list.append(formatted)
    if not cleaned_list:
        return None
    joined = ", ".join(cleaned_list)
    if len(joined) <= max_chars:
        return joined
    # Keep whole numbers without slicing mid-number
    out: list[str] = []
    total = 0
    for item in cleaned_list:
        extra = len(item) + (2 if out else 0)
        if total + extra > max_chars:
            break
        out.append(item)
        total += extra
    return ", ".join(out) or None


def clean_emails(raw: str | None, *, max_chars: int = EMAIL_COLUMN_CHARS) -> str | None:
    """Lowercase, strip noise/mailto:, drop junk placeholders, and deduplicate emails."""
    if not raw:
        return raw
    cleaned_list: list[str] = []
    seen: set[str] = set()
    for part in _EMAIL_SPLIT_RE.split(raw):
        candidate = _normalize_text(part).strip("<>\"'.,;:()[]")
        if not candidate:
            continue
        if candidate.lower().startswith("mailto:"):
            candidate = candidate[7:]
        if "?" in candidate:
            candidate = candidate.split("?", 1)[0]
        candidate = candidate.strip(".,;:")
        lower = candidate.lower()
        if not candidate or lower in _JUNK_VALUES or lower in _JUNK_EMAILS:
            continue
        if _ASSET_EXT_RE.search(lower):
            continue
        if "@" not in candidate:
            continue
        try:
            validated = validate_email(candidate, check_deliverability=False)
            norm = validated.normalized.lower()
        except EmailNotValidError:
            continue
        if norm in _JUNK_EMAILS or norm.endswith("@sentry.io"):
            continue
        if norm not in seen:
            seen.add(norm)
            cleaned_list.append(norm)
    if not cleaned_list:
        return None
    out: list[str] = []
    total = 0
    for item in cleaned_list:
        extra = len(item) + (2 if out else 0)
        if total + extra > max_chars:
            break
        out.append(item)
        total += extra
    return ", ".join(out) or None


def preview_clean_data(
    result: Result,
    *,
    strip_legal_suffixes: bool = True,
    title_case_city: bool = True,
    normalize_website: bool = True,
    normalize_phones: bool = True,
    normalize_emails: bool = True,
) -> dict[str, tuple[str | None, str | None]]:
    """Return `{field: (old_value, new_value)}` for fields that would change without mutating."""
    diffs: dict[str, tuple[str | None, str | None]] = {}
    if strip_legal_suffixes and result.name:
        cleaned = clean_business_name(result.name)
        if cleaned != result.name:
            diffs["name"] = (result.name, cleaned)
    if title_case_city and result.city:
        cleaned = clean_city(result.city)
        if cleaned != result.city:
            diffs["city"] = (result.city, cleaned)
    if normalize_website and result.website:
        cleaned = clean_website(result.website)
        if cleaned != result.website:
            diffs["website"] = (result.website, cleaned)
    if normalize_phones:
        if result.phone:
            cleaned = clean_phones(
                result.phone, country=result.country, max_chars=PHONE_COLUMN_CHARS
            )
            if cleaned != result.phone:
                diffs["phone"] = (result.phone, cleaned)
        if result.mobile_phone:
            cleaned_m = clean_phones(
                result.mobile_phone, country=result.country, max_chars=_MOBILE_MAX_CHARS
            )
            if cleaned_m != result.mobile_phone:
                diffs["mobile_phone"] = (result.mobile_phone, cleaned_m)
    if normalize_emails and result.email:
        cleaned_e = clean_emails(result.email, max_chars=EMAIL_COLUMN_CHARS)
        if cleaned_e != result.email:
            diffs["email"] = (result.email, cleaned_e)
    return diffs


def apply_clean_data(
    result: Result,
    *,
    strip_legal_suffixes: bool = True,
    title_case_city: bool = True,
    normalize_website: bool = True,
    normalize_phones: bool = True,
    normalize_emails: bool = True,
) -> list[str]:
    diffs = preview_clean_data(
        result,
        strip_legal_suffixes=strip_legal_suffixes,
        title_case_city=title_case_city,
        normalize_website=normalize_website,
        normalize_phones=normalize_phones,
        normalize_emails=normalize_emails,
    )
    for field, (_old, new_val) in diffs.items():
        setattr(result, field, new_val)
    return list(diffs.keys())
