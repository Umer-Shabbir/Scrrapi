"""DNS MX-record and disposable-domain verification with TTL caching & Null-MX handling.

Supports RFC 7505 Null MX (`MX 0 .`) rejection, disposable throwaway domain detection,
and a lightweight in-memory TTL cache so repeated checks for common domains (e.g.
`gmail.com`, `outlook.com`) only pay a single DNS round-trip.
"""

from __future__ import annotations

import logging
import time

import dns.exception
import dns.resolver

logger = logging.getLogger(__name__)

_RESOLVER_TIMEOUT_S = 5.0
_CACHE_TTL_S = 600.0
_CACHE_MAX_ENTRIES = 2048

# domain -> (is_valid, status, expires_at_monotonic)
_MX_CACHE: dict[str, tuple[bool, str, float]] = {}

DISPOSABLE_EMAIL_DOMAINS = frozenset(
    {
        "10minutemail.com",
        "10minutemail.net",
        "dispostable.com",
        "emailondeck.com",
        "fakeinbox.com",
        "getnada.com",
        "guerrillamail.biz",
        "guerrillamail.com",
        "guerrillamail.de",
        "guerrillamail.info",
        "guerrillamail.net",
        "guerrillamail.org",
        "harakirimail.com",
        "inboxkitten.com",
        "maildrop.cc",
        "mailinator.com",
        "mailinator.net",
        "mailnesia.com",
        "mintemail.com",
        "mohmal.com",
        "sharklasers.com",
        "spam4.me",
        "temp-mail.io",
        "temp-mail.org",
        "tempmail.com",
        "tempmail.plus",
        "tempmailo.com",
        "throwaway.email",
        "throwawaymail.com",
        "trashmail.com",
        "trashmail.net",
        "yopmail.com",
        "yopmail.fr",
        "yopmail.net",
    }
)


def clear_mx_cache() -> None:
    """Clear the in-memory DNS MX cache (used in tests)."""
    _MX_CACHE.clear()


def is_disposable_email_domain(domain: str | None) -> bool:
    """Return True if `domain` (or a parent of it) is a known throwaway/disposable provider."""
    if not domain:
        return False
    host = domain.strip().lower().rstrip(".")
    return any(host == d or host.endswith(f".{d}") for d in DISPOSABLE_EMAIL_DOMAINS)


def _store_cache(domain: str, ok: bool, status: str) -> None:
    if len(_MX_CACHE) >= _CACHE_MAX_ENTRIES:
        # Evict oldest 25% cheaply to keep memory bounded
        now = time.monotonic()
        expired = [k for k, (_ok, _st, exp) in _MX_CACHE.items() if exp <= now]
        for k in expired:
            _MX_CACHE.pop(k, None)
        if len(_MX_CACHE) >= _CACHE_MAX_ENTRIES:
            for k in list(_MX_CACHE.keys())[: _CACHE_MAX_ENTRIES // 4]:
                _MX_CACHE.pop(k, None)
    _MX_CACHE[domain] = (ok, status, time.monotonic() + _CACHE_TTL_S)


def check_email_mx_detailed(domain: str | None) -> tuple[bool, str]:
    """Check whether `domain` publishes a usable MX record.

    Returns `(is_usable, status)` where `status` is one of:
    - `"ok"`: at least one non-null MX host
    - `"null_mx"`: RFC 7505 Null MX (`0 .` — domain explicitly rejects mail)
    - `"no_mx"`: NXDOMAIN / NoAnswer / NoNameservers
    - `"timeout"`: transient DNS timeout (not cached)
    - `"error"`: unexpected resolver error (not cached)
    - `"invalid"`: empty or malformed domain
    """
    if not domain:
        return False, "invalid"
    host = domain.strip().lower().rstrip(".")
    if not host or "." not in host or " " in host:
        return False, "invalid"

    now = time.monotonic()
    cached = _MX_CACHE.get(host)
    if cached is not None and cached[2] > now:
        return cached[0], cached[1]

    try:
        answer = dns.resolver.resolve(host, "MX", lifetime=_RESOLVER_TIMEOUT_S)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        _store_cache(host, False, "no_mx")
        return False, "no_mx"
    except dns.exception.Timeout:
        # Never cache transient timeouts
        return False, "timeout"
    except Exception:
        logger.warning("MX lookup failed unexpectedly", exc_info=True, extra={"domain": host})
        return False, "error"

    if not answer or len(answer) == 0:
        _store_cache(host, False, "no_mx")
        return False, "no_mx"

    # RFC 7505 Null MX: single record with empty exchange "." means domain rejects all email
    has_real_mx = False
    for rdata in answer:
        exchange = str(getattr(rdata, "exchange", "") or "").strip()
        if exchange and exchange != ".":
            has_real_mx = True
            break
    if not has_real_mx:
        _store_cache(host, False, "null_mx")
        return False, "null_mx"

    _store_cache(host, True, "ok")
    return True, "ok"


def has_mx_record(domain: str) -> bool:
    """Whether `domain` publishes at least one usable (non-null) MX record."""
    ok, _status = check_email_mx_detailed(domain)
    return ok
