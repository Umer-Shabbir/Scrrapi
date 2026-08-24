"""Utility for detecting generic role-based email addresses versus direct personal addresses.

Generic role-based emails (info@, contact@, support@, sales@, etc.) are commonly found
on business homepages and contact pages, but represent low-converting switchboard inboxes.
Direct personal emails (john.doe@, sarah@, etc.) are significantly higher value.

This module provides detection logic to trigger third-party waterfall enrichment cascades
when only generic emails (or no emails) are found by web scrapers.
"""

from __future__ import annotations

import re

from app.scraping.common.email_miner import is_valid_email

_TRAILING_DIGITS_RE = re.compile(r"\d+$")

# Common generic and department-level role-based email prefixes (safe for
# exact match, separator-stripped match, and first-token match like info.austin@).
GENERIC_EMAIL_PREFIXES = {
    "info",
    "information",
    "contact",
    "contactus",
    "contact-us",
    "sales",
    "support",
    "customersupport",
    "customer-support",
    "techsupport",
    "hello",
    "admin",
    "administrator",
    "office",
    "help",
    "helpdesk",
    "billing",
    "inquiries",
    "inquiry",
    "service",
    "services",
    "team",
    "general",
    "mail",
    "mailbox",
    "inbox",
    "press",
    "media",
    "jobs",
    "careers",
    "recruiting",
    "recruitment",
    "talent",
    "marketing",
    "customercare",
    "customer-care",
    "customerservice",
    "customer-service",
    "frontdesk",
    "front-desk",
    "frontoffice",
    "front-office",
    "backoffice",
    "back-office",
    "reception",
    "concierge",
    "enquiries",
    "enquiry",
    "feedback",
    "complaints",
    "orders",
    "order",
    "shipping",
    "returns",
    "quotes",
    "quote",
    "estimates",
    "estimate",
    "dispatch",
    "appointments",
    "appointment",
    "schedule",
    "scheduling",
    "desk",
    "booking",
    "bookings",
    "reservations",
    "reservation",
    "privacy",
    "legal",
    "compliance",
    "security",
    "abuse",
    "accounting",
    "accounts",
    "finance",
    "invoices",
    "invoice",
    "payments",
    "payroll",
    "management",
    "operations",
    "partnerships",
    "partners",
    "admissions",
    "enrollment",
    "intake",
    "referrals",
    "referral",
    "community",
    "events",
    "welcome",
    "connect",
    "newsletter",
    "newsletters",
    "notifications",
    "notification",
    "alerts",
    "alert",
    "subscribe",
    "unsubscribe",
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "mailer-daemon",
    "mailerdaemon",
    "bounces",
    "bounce",
    "webmaster",
    "postmaster",
    "hostmaster",
    "officemanager",
}

# Very short abbreviations/greetings that are generic as exact local parts
# (e.g. hi@, hr@, it@) but shouldn't trigger false positives as first tokens.
_EXACT_ONLY_GENERIC_PREFIXES = {
    "hi",
    "hey",
    "ask",
    "hq",
    "hr",
    "it",
    "pr",
    "ops",
    "mgmt",
    "corp",
    "main",
    "care",
    "shop",
    "store",
    "staff",
    "clinic",
    "studio",
    "dental",
    "office",
}


def is_generic_email(email: str | None) -> bool:
    """Determine whether an email address is a generic / role-based inbox.

    Returns True for missing, malformed, or role-based addresses.
    """
    if not email:
        return True
    cleaned = email.strip().strip("<>\"'")
    if cleaned.lower().startswith("mailto:"):
        cleaned = cleaned[7:].split("?", 1)[0].strip()
    if "@" not in cleaned:
        return True

    local_raw, _, domain_raw = cleaned.partition("@")
    domain = domain_raw.strip().lower()
    if not local_raw.strip() or not domain or "." not in domain or " " in cleaned:
        return True

    # Strip +subaddress tag (e.g. info+website@ -> info)
    local_part = local_raw.strip().lower().split("+", 1)[0]
    if not local_part:
        return True

    # Exact match (includes short exact-only prefixes like hi@, hr@, hq@)
    if local_part in GENERIC_EMAIL_PREFIXES or local_part in _EXACT_ONLY_GENERIC_PREFIXES:
        return True

    # Separator-stripped match (e.g. contact-us, no.reply, customer_service)
    cleaned_local = local_part.replace(".", "").replace("-", "").replace("_", "")
    if cleaned_local in GENERIC_EMAIL_PREFIXES:
        return True
    if _TRAILING_DIGITS_RE.sub("", cleaned_local) in GENERIC_EMAIL_PREFIXES:
        return True

    # First-token match (e.g. info.austin@, sales_team@, info2.nyc@),
    # without misclassifying personal addresses like john.team@ or sarah.sales@.
    tokens = [
        t for t in local_part.replace(".", " ").replace("-", " ").replace("_", " ").split() if t
    ]
    if tokens:
        first = tokens[0]
        first_alpha = _TRAILING_DIGITS_RE.sub("", first)
        if first in GENERIC_EMAIL_PREFIXES or (
            first_alpha and first_alpha in GENERIC_EMAIL_PREFIXES
        ):
            return True

    return False


def extract_valid_emails(raw_email: str | None) -> list[str]:
    """Return all syntactically valid emails from a comma/semicolon-separated field."""
    if not raw_email:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,;]+", raw_email):
        candidate = part.strip().strip("<>\"'")
        if candidate.lower().startswith("mailto:"):
            candidate = candidate[7:].split("?", 1)[0].strip()
        if not candidate:
            continue
        if is_valid_email(candidate):
            low = candidate.lower()
            if low not in seen:
                seen.add(low)
                out.append(candidate)
    return out


def find_personal_email(raw_email: str | None) -> str | None:
    """Return the first direct personal (non-generic) email from a CSV email field, if any."""
    for candidate in extract_valid_emails(raw_email):
        if not is_generic_email(candidate):
            return candidate
    return None


def has_only_generic_emails(emails: list[str]) -> bool:
    """Check if the provided list of emails contains zero personal/direct email addresses.

    Returns True if:
    - The email list is empty, OR
    - Every valid email in the list is a generic role-based address.
    """
    valid_emails = [e for e in emails if is_valid_email(e)]
    if not valid_emails:
        return True

    return all(is_generic_email(e) for e in valid_emails)
