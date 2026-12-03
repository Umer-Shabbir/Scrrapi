"""Deterministic cross-job business identity & deduplication helpers.

Used by Lead Sets whenever leads from one or more Jobs (or other Sets) are
added or merged. Keeps the record with the newest `scraped_at` when two rows
share the same normalized business identity.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from urllib.parse import urlparse

from app.db.models.result import Result

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_DIGITS_RE = re.compile(r"\D+")


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return _NON_ALNUM_RE.sub(" ", value.strip().lower()).strip()


def _normalize_phone(value: str | None) -> str:
    if not value:
        return ""
    first = value.split(",")[0].strip()
    digits = _DIGITS_RE.sub("", first)
    if len(digits) < 7:
        return ""
    # Use last 10 digits when a country code is present so "+1 512-555-0100"
    # matches "(512) 555-0100".
    return digits[-10:] if len(digits) > 10 else digits


def _normalize_domain(value: str | None) -> str:
    if not value:
        return ""
    raw = value.strip().lower()
    if not raw:
        return ""
    candidate = raw if re.match(r"^https?://", raw) else f"https://{raw}"
    try:
        host = urlparse(candidate).netloc.lower()
    except ValueError:
        return ""
    if ":" in host:
        host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def _digest(prefix: str, material: str) -> str:
    hashed = hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]
    return f"{prefix}:{hashed}"


def compute_dedupe_key(result: Result) -> str:
    """Compute a stable, <=128-char identity key for strict per-Set dedupe.

    Priority order:
      1. `place_key` (existing cross-job business key written by workers)
      2. normalized `name` + normalized primary `phone`
      3. normalized `name` + normalized `website` host
      4. normalized `name` + normalized `address` + normalized `city`
      5. fallback to `id:<uuid>` so unidentifiable rows aren't collapsed together
    """
    place_key = (result.place_key or "").strip()
    if place_key:
        if len(place_key) <= 64:
            return f"pk:{place_key}"
        return _digest("pk", place_key)

    norm_name = _normalize_text(result.name)
    norm_phone = _normalize_phone(result.phone)
    if norm_name and norm_phone:
        return _digest("np", f"{norm_name}|{norm_phone}")

    norm_domain = _normalize_domain(result.website)
    if norm_name and norm_domain:
        return _digest("nw", f"{norm_name}|{norm_domain}")

    norm_addr = _normalize_text(result.address)
    norm_city = _normalize_text(result.city)
    if norm_name and (norm_addr or norm_city):
        return _digest("na", f"{norm_name}|{norm_addr}|{norm_city}")

    return f"id:{result.id}"


def pick_newer(candidate: Result, existing: Result) -> bool:
    """Return True if `candidate` should replace `existing` (strictly newer scrape)."""
    cand_ts = candidate.scraped_at or datetime.min
    exist_ts = existing.scraped_at or datetime.min
    if cand_ts != exist_ts:
        return cand_ts > exist_ts
    return str(candidate.id) > str(existing.id)
