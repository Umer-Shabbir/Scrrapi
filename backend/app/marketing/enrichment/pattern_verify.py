"""In-house email pattern inference + cheap bulk email verification."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass

import httpx

from app.scraping.common.email_verify import has_mx_record

logger = logging.getLogger(__name__)

_HONORIFICS = {"mr", "mrs", "ms", "dr", "prof", "sir"}
_NON_ALPHA_RE = re.compile(r"[^a-z]")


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


def parse_person_name(decision_maker: str | None) -> tuple[str, str]:
    """Extract normalized `(first, last)` from `'Dr. Sarah Jenkins, Owner'`."""
    if not decision_maker:
        return "", ""
    base = decision_maker.split(",")[0].split("-")[0].strip()
    tokens = [t for t in base.split() if t]
    if tokens and tokens[0].lower().rstrip(".") in _HONORIFICS:
        tokens = tokens[1:]
    if len(tokens) < 2:
        return (_ascii_lower_alpha(tokens[0]), "") if tokens else ("", "")
    return _ascii_lower_alpha(tokens[0]), _ascii_lower_alpha(tokens[-1])


def generate_email_patterns(decision_maker: str | None, domain: str | None) -> list[str]:
    """Generate ranked candidate email addresses for `decision_maker` at `domain`."""
    if not domain:
        return []
    host = domain.strip().lower().removeprefix("www.")
    if "://" in host:
        host = host.split("://", 1)[1].split("/", 1)[0].removeprefix("www.")
    if "." not in host:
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
    candidates = generate_email_patterns(decision_maker, domain)[: max(1, min(7, max_candidates))]
    if not candidates:
        return PatternVerifyResult(
            found=False,
            status="not_found",
            provider=provider,
            summary="Need both a decision-maker name and valid domain",
        )

    host = candidates[0].split("@", 1)[1]
    if not has_mx_record(host):
        return PatternVerifyResult(
            found=False,
            status="invalid",
            provider="mx_only",
            summary=f"Domain '{host}' has no MX records",
        )

    keys = api_keys or {}
    key_map = {
        "millionverifier": ("millionverifierApiKey", _verify_millionverifier),
        "zerobounce": ("zerobounceApiKey", _verify_zerobounce),
        "neverbounce": ("neverbounceApiKey", _verify_neverbounce),
    }
    order = (
        [provider.lower()]
        if provider and provider.lower() in key_map
        else ["millionverifier", "zerobounce", "neverbounce"]
    )
    chosen_provider = "mx_only"
    chosen_key: str | None = None
    verifier_fn = None
    if provider.lower() != "mx_only":
        for name in order:
            key_field, fn = key_map[name]
            k = keys.get(name) or keys.get(key_field)
            if k:
                chosen_provider = name
                chosen_key = k
                verifier_fn = fn
                break

    # Free MX-only fallback: return the top-ranked candidate marked mx_only
    if not chosen_key or verifier_fn is None:
        return PatternVerifyResult(
            found=True,
            email=candidates[0],
            status="mx_only",
            provider="mx_only",
            tested_count=1,
            summary=f"MX valid; inferred top pattern {candidates[0]} (no verifier key set)",
        )

    tested = 0
    catch_all_hit: str | None = None
    try:
        own = None if client is not None else httpx.Client(timeout=12.0)
        active_client = client if client is not None else own
        assert active_client is not None
        try:
            for cand in candidates:
                tested += 1
                verdict = verifier_fn(cand, chosen_key, active_client)
                if verdict == "valid":
                    return PatternVerifyResult(
                        found=True,
                        email=cand,
                        status="valid",
                        provider=chosen_provider,
                        tested_count=tested,
                        summary=f"Verified {cand} via {chosen_provider} ({tested} checked)",
                    )
                if verdict == "catch_all" and catch_all_hit is None:
                    catch_all_hit = cand
        finally:
            if own is not None:
                own.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Bulk email verification error", exc_info=True)
        return PatternVerifyResult(
            found=False,
            status="not_found",
            provider=chosen_provider,
            tested_count=tested,
            summary=f"{chosen_provider} error: {exc}",
        )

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
            f"Domain is catch-all ({tested} checked)"
            if catch_all_hit
            else f"No verified email across {tested} patterns ({chosen_provider})"
        ),
    )
