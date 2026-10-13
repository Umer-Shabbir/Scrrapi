"""In-house email pattern inference + cheap bulk email verification."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.scraping.common.email_verify import has_mx_record
from app.scraping.common.website_finder import is_directory_url

logger = logging.getLogger(__name__)

VALID_VERIFY_PROVIDERS = ("auto", "millionverifier", "zerobounce", "neverbounce", "mx_only")

_HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir", "dame", "rev", "hon"}
_SUFFIXES = {
    "jr", "sr", "ii", "iii", "iv", "v", "phd", "md", "dds", "dmd", "do", "dvm",
    "cpa", "esq", "rn", "pe", "mba", "jd", "od", "pa", "np",
}
_NON_NAME_FIRST_TOKENS = {
    "owner", "founder", "cofounder", "ceo", "cfo", "cto", "coo", "president",
    "manager", "director", "partner", "admin", "info", "contact", "sales",
    "support", "team", "office", "staff", "general", "help", "frontdesk",
    "llc", "inc", "ltd", "corp", "company", "clinic", "studio",
}
_FREE_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "ymail.com",
        "hotmail.com", "hotmail.co.uk", "outlook.com", "live.com", "msn.com",
        "icloud.com", "me.com", "mac.com", "aol.com", "protonmail.com", "proton.me",
        "pm.me", "gmx.com", "gmx.net", "zoho.com", "mail.com", "yandex.com",
        "yandex.ru", "fastmail.com", "hey.com", "duck.com",
    }
)
_NON_ALPHA_RE = re.compile(r"[^a-z]")
_SECRET_QUERY_RE = re.compile(
    r"([?&](?:api_key|api_token|api|key|guid)=)[^&\s'\"\]\)]+",
    re.IGNORECASE,
)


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


@dataclass(slots=True)
class PatternVerifyResult:
    found: bool
    email: str | None = None
    status: str = "unverified"  # valid | catch_all | mx_only | invalid | not_found
    provider: str = "mx_only"
    tested_count: int = 0
    summary: str = ""


def _ascii_lower_alpha(raw: str) -> str:
    norm = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    return _NON_ALPHA_RE.sub("", norm.lower())


def normalize_corporate_domain(domain: str | None) -> str | None:
    """Return clean corporate hostname, or None for invalid/webmail/directory domains."""
    if not domain:
        return None
    raw = domain.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        host = (urlsplit(raw).hostname or "").lower().rstrip(".").removeprefix("www.")
    except ValueError:
        return None
    if not host or "." not in host or " " in host:
        return None
    if host in _FREE_EMAIL_DOMAINS:
        return None
    if is_directory_url(f"https://{host}"):
        return None
    return host


def parse_person_name(decision_maker: str | None) -> tuple[str, str]:
    """Extract normalized `(first, last)` from `'Dr. Sarah Jenkins Jr., Owner'`."""
    if not decision_maker:
        return "", ""
    base = decision_maker.split(",")[0].split(" - ")[0].split(" – ")[0].split(" — ")[0].strip()
    tokens = [t.strip() for t in base.split() if t.strip()]
    # Strip stacked honorifics (e.g. "Dr. Rev. Sarah Jenkins")
    while tokens and _ascii_lower_alpha(tokens[0]) in _HONORIFICS:
        tokens = tokens[1:]
    # Strip trailing credentials/suffixes (e.g. "Sarah Jenkins Jr. DDS")
    while tokens and _ascii_lower_alpha(tokens[-1]) in _SUFFIXES:
        tokens = tokens[:-1]
    if not tokens:
        return "", ""
    first = _ascii_lower_alpha(tokens[0])
    if len(first) < 2 or first in _NON_NAME_FIRST_TOKENS:
        return "", ""
    if len(tokens) < 2:
        return first, ""
    last = _ascii_lower_alpha(tokens[-1])
    if last in _NON_NAME_FIRST_TOKENS:
        last = ""
    return first, last


def generate_email_patterns(decision_maker: str | None, domain: str | None) -> list[str]:
    """Generate ranked candidate email addresses for `decision_maker` at a corporate `domain`."""
    host = normalize_corporate_domain(domain)
    if not host:
        return []

    first, last = parse_person_name(decision_maker)
    if not first:
        return []
    if not last:
        return [f"{first}@{host}"]

    candidates = [
        f"{first}@{host}",
        f"{first}.{last}@{host}",
        f"{first[0]}{last}@{host}",
        f"{first}{last[0]}@{host}",
        f"{first[0]}.{last}@{host}",
        f"{first}_{last}@{host}",
        f"{last}@{host}",
    ]
    return list(dict.fromkeys(candidates))


def _verify_millionverifier(email: str, api_key: str, client: httpx.Client) -> str:
    resp = client.get(
        "https://api.millionverifier.com/api/v3/",
        params={"api": api_key, "email": email, "timeout": 10},
    )
    resp.raise_for_status()
    result = str(resp.json().get("result") or "").lower()
    if result == "ok":
        return "valid"
    if result == "catch_all":
        return "catch_all"
    if result in {"invalid", "disposable"}:
        return "invalid"
    return "unknown"


def _verify_zerobounce(email: str, api_key: str, client: httpx.Client) -> str:
    resp = client.get(
        "https://api.zerobounce.net/v2/validate",
        params={"api_key": api_key, "email": email},
    )
    resp.raise_for_status()
    status = str(resp.json().get("status") or "").lower()
    if status == "valid":
        return "valid"
    if status == "catch-all":
        return "catch_all"
    if status in {"invalid", "spamtrap", "abuse", "do_not_mail"}:
        return "invalid"
    return "unknown"


def _verify_neverbounce(email: str, api_key: str, client: httpx.Client) -> str:
    resp = client.get(
        "https://api.neverbounce.com/v4/single/check",
        params={"key": api_key, "email": email},
    )
    resp.raise_for_status()
    result = str(resp.json().get("result") or "").lower()
    if result == "valid":
        return "valid"
    if result == "catchall":
        return "catch_all"
    if result in {"invalid", "disposable"}:
        return "invalid"
    return "unknown"


def infer_and_verify_email(
    *,
    decision_maker: str | None,
    domain: str | None,
    provider: str = "auto",
    api_keys: dict[str, str | None] | None = None,
    accept_catch_all: bool = False,
    max_candidates: int = 5,
    client: httpx.Client | None = None,
) -> PatternVerifyResult:
    try:
        cap = max(1, min(7, int(max_candidates)))
    except (TypeError, ValueError):
        cap = 5

    host = normalize_corporate_domain(domain)
    if not host:
        return PatternVerifyResult(
            found=False,
            status="not_found",
            provider=provider,
            summary="Need a valid corporate domain (skips webmail/directory domains)",
        )

    candidates = generate_email_patterns(decision_maker, host)[:cap]
    if not candidates:
        return PatternVerifyResult(
            found=False,
            status="not_found",
            provider=provider,
            summary="Need a valid decision-maker name to infer email patterns",
        )

    if not has_mx_record(host):
        return PatternVerifyResult(
            found=False,
            status="invalid",
            provider="mx_only",
            summary=f"Domain '{host}' has no MX records",
        )

    req_provider = (provider or "auto").strip().lower()
    keys = api_keys or {}
    key_map = {
        "millionverifier": ("millionverifierApiKey", _verify_millionverifier),
        "zerobounce": ("zerobounceApiKey", _verify_zerobounce),
        "neverbounce": ("neverbounceApiKey", _verify_neverbounce),
    }
    order = (
        [req_provider]
        if req_provider in key_map
        else ["millionverifier", "zerobounce", "neverbounce"]
    )
    configured: list[tuple[str, str, object]] = []
    if req_provider != "mx_only":
        for name in order:
            key_field, fn = key_map[name]
            k = (keys.get(name) or keys.get(key_field) or "").strip()
            if k:
                configured.append((name, k, fn))

    # Free MX-only fallback: return the top-ranked candidate marked mx_only
    if not configured:
        return PatternVerifyResult(
            found=True,
            email=candidates[0],
            status="mx_only",
            provider="mx_only",
            tested_count=1,
            summary=f"MX valid; inferred top pattern {candidates[0]} (no verifier key set)",
        )

    errors: list[str] = []
    own = None if client is not None else httpx.Client(timeout=12.0)
    active_client = client if client is not None else own
    assert active_client is not None
    try:
        for chosen_provider, chosen_key, verifier_fn in configured:
            tested = 0
            catch_all_hit: str | None = None
            provider_failed = False
            try:
                for cand in candidates:
                    tested += 1
                    verdict = verifier_fn(cand, chosen_key, active_client)  # type: ignore[operator]
                    if verdict == "valid":
                        return PatternVerifyResult(
                            found=True,
                            email=cand,
                            status="valid",
                            provider=chosen_provider,
                            tested_count=tested,
                            summary=f"Verified {cand} via {chosen_provider} ({tested} checked)",
                        )
                    if verdict == "catch_all":
                        # Short-circuit: a catch-all domain accepts every address, so checking
                        # remaining patterns wastes verification credits for zero signal.
                        catch_all_hit = cand
                        break
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response is not None else 0
                safe_msg = redact_query_secrets(str(exc))
                if status_code == 429:
                    retry_after = _parse_retry_after_s(exc.response)
                    hint = f", retry after {retry_after}s" if retry_after else ""
                    logger.warning(
                        "Bulk email verification rate limited (%s HTTP 429%s)",
                        chosen_provider,
                        hint,
                    )
                    errors.append(f"{chosen_provider}: rate limited (HTTP 429{hint})")
                    break
                logger.warning(
                    "Bulk email verification error (%s): %s", chosen_provider, safe_msg
                )
                errors.append(f"{chosen_provider}: {safe_msg}")
                provider_failed = True
            except Exception as exc:  # noqa: BLE001
                safe_msg = redact_query_secrets(str(exc))
                logger.warning(
                    "Bulk email verification error (%s): %s", chosen_provider, safe_msg
                )
                errors.append(f"{chosen_provider}: {safe_msg}")
                provider_failed = True

            if provider_failed:
                continue

            if catch_all_hit and accept_catch_all:
                return PatternVerifyResult(
                    found=True,
                    email=catch_all_hit,
                    status="catch_all",
                    provider=chosen_provider,
                    tested_count=tested,
                    summary=f"Catch-all accepted: {catch_all_hit} ({chosen_provider})",
                )
            return PatternVerifyResult(
                found=False,
                status="catch_all" if catch_all_hit else "not_found",
                provider=chosen_provider,
                tested_count=tested,
                summary=(
                    f"Domain is catch-all (stopped after {tested} check to save credits)"
                    if catch_all_hit
                    else f"No verified email across {tested} patterns ({chosen_provider})"
                ),
            )
    finally:
        if own is not None:
            own.close()

    return PatternVerifyResult(
        found=False,
        status="not_found",
        provider=configured[-1][0],
        tested_count=0,
        summary=f"Verification error: {'; '.join(errors)[:240]}",
    )
