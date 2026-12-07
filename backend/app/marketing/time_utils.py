"""Timezone-safe UTC helpers returning naive UTC datetimes matching DB columns."""

from __future__ import annotations

from datetime import UTC, datetime


def utc_now() -> datetime:
    """Return current UTC time as a naive datetime (no Python 3.12 deprecation warning)."""
    return datetime.now(UTC).replace(tzinfo=None)
