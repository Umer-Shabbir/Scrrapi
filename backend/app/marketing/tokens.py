"""Email personalization token catalog, multi-email extraction, and rendering.

Supports `{{token}}` and `{{token|fallback}}` syntax across subjects, plain-text
bodies, and optional HTML bodies (HTML-escaping substituted values in HTML mode).
"""

from __future__ import annotations

import html
import random
import re
from typing import TYPE_CHECKING

from email_validator import EmailNotValidError, validate_email

if TYPE_CHECKING:
    from app.db.models.marketing import EmailAccount
    from app.db.models.result import Result

_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)(?:\s*\|\s*([^}]*))?\s*\}\}")
# Matches single-brace spintax `{a|b|c}` while ignoring double-brace `{{tokens}}`
_SPINTAX_RE = re.compile(r"(?<!\{)\{([^{}]*\|[^{}]*)\}(?!\})")

TOKEN_CATALOG: list[dict[str, str]] = [
    # Business
    {"token": "name", "label": "Business Name", "group": "Business", "example": "Acme Plumbing"},
    {"token": "category", "label": "Category", "group": "Business", "example": "Plumber"},
    {"token": "website", "label": "Website", "group": "Business", "example": "https://acme.example"},
    {"token": "rating", "label": "Rating", "group": "Business", "example": "4.8"},
    {"token": "reviews_count", "label": "Reviews Count", "group": "Business", "example": "142"},
    # Contact
    {
        "token": "decision_maker",
        "label": "Decision Maker",
        "group": "Contact",
        "example": "Sarah Jenkins, Owner",
    },
    {
        "token": "decision_maker_first_name",
        "label": "First Name",
        "group": "Contact",
        "example": "Sarah",
    },
    {
        "token": "email",
        "label": "Primary Email",
        "group": "Contact",
        "example": "sarah@acme.example",
    },
    {"token": "phone", "label": "Phone", "group": "Contact", "example": "(512) 555-0192"},
    {
        "token": "mobile_phone",
        "label": "Mobile Phone",
        "group": "Contact",
        "example": "(512) 555-0148",
    },
    # Location
    {"token": "address", "label": "Address", "group": "Location", "example": "104 Congress Ave"},
    {"token": "city", "label": "City", "group": "Location", "example": "Austin"},
    {"token": "state", "label": "State / Region", "group": "Location", "example": "TX"},
    {"token": "country", "label": "Country", "group": "Location", "example": "United States"},
    {"token": "zip_code", "label": "ZIP / Postal", "group": "Location", "example": "78701"},
    # Enrichment & AI
    {
        "token": "sentiment_label",
        "label": "Review Sentiment",
        "group": "Enrichment",
        "example": "Positive",
    },
    {
        "token": "pain_points",
        "label": "Pain Points",
        "group": "Enrichment",
        "example": "Slow callback response times",
    },
    {"token": "tech_stack", "label": "Tech Stack", "group": "Enrichment", "example": "WordPress"},
    {
        "token": "is_unclaimed",
        "label": "Unclaimed Listing",
        "group": "Enrichment",
        "example": "Yes",
    },
    {"token": "tags", "label": "Lead Tags", "group": "Enrichment", "example": "vip, warm"},
    {
        "token": "ai_icebreaker",
        "label": "AI Icebreaker",
        "group": "AI",
        "example": "Loved seeing your 142 five-star reviews across Austin.",
    },
    # Social
    {"token": "facebook", "label": "Facebook", "group": "Social", "example": "https://fb.com/acme"},
    {
        "token": "instagram",
        "label": "Instagram",
        "group": "Social",
        "example": "https://instagram.com/acme",
    },
    {
        "token": "linkedin",
        "label": "LinkedIn",
        "group": "Social",
        "example": "https://linkedin.com/company/acme",
    },
    {"token": "twitter", "label": "Twitter / X", "group": "Social", "example": "https://x.com/acme"},
    {"token": "youtube", "label": "YouTube", "group": "Social", "example": "https://youtube.com/@acme"},
    {"token": "tiktok", "label": "TikTok", "group": "Social", "example": "https://tiktok.com/@acme"},
    # Social Enrichment (from Facebook / Instagram / LinkedIn Scraper nodes)
    {
        "token": "fb_bio",
        "label": "Facebook Bio",
        "group": "Social",
        "example": "Family-owned plumbing since 1998.",
    },
    {
        "token": "fb_followers",
        "label": "Facebook Followers",
        "group": "Social",
        "example": "1240",
    },
    {
        "token": "fb_category",
        "label": "Facebook Category",
        "group": "Social",
        "example": "Plumbing Service",
    },
    {
        "token": "fb_latest_post",
        "label": "Facebook Latest Post Date",
        "group": "Social",
        "example": "2026-12-20",
    },
    {
        "token": "ig_bio",
        "label": "Instagram Bio",
        "group": "Social",
        "example": "24/7 emergency plumbing in Austin",
    },
    {
        "token": "ig_followers",
        "label": "Instagram Followers",
        "group": "Social",
        "example": "4300",
    },
    {
        "token": "ig_posts_count",
        "label": "Instagram Posts Count",
        "group": "Social",
        "example": "88",
    },
    {
        "token": "li_headline",
        "label": "LinkedIn Headline",
        "group": "Social",
        "example": "Commercial & Residential Plumbing",
    },
    {
        "token": "li_industry",
        "label": "LinkedIn Industry",
        "group": "Social",
        "example": "Construction",
    },
    {
        "token": "li_employees",
        "label": "LinkedIn Employees",
        "group": "Social",
        "example": "11-50 employees",
    },
    {
        "token": "li_followers",
        "label": "LinkedIn Followers",
        "group": "Social",
        "example": "850",
    },
    # Sender
    {"token": "sender_name", "label": "Sender Name", "group": "Sender", "example": "Alex Rivera"},
    {
        "token": "sender_email",
        "label": "Sender Email",
        "group": "Sender",
        "example": "alex@company.example",
    },
    {
        "token": "unsubscribe_url",
        "label": "Unsubscribe URL",
        "group": "Sender",
        "example": "https://app.example/api/marketing/unsubscribe/sample",
    },
]

KNOWN_TOKENS: frozenset[str] = frozenset(item["token"] for item in TOKEN_CATALOG)


def extract_primary_email(raw_email: str | None) -> str | None:
    """Return the first syntactically valid address from a comma-joined email field."""
    if not raw_email:
        return None
    for part in raw_email.split(","):
        candidate = part.strip()
        if not candidate:
            continue
        try:
            validated = validate_email(candidate, check_deliverability=False)
            return validated.normalized
        except EmailNotValidError:
            continue
    return None


def _derive_first_name(decision_maker: str | None) -> str:
    if not decision_maker:
        return ""
    cleaned = decision_maker.split(",")[0].split("-")[0].strip()
    if not cleaned:
        return ""
    # Skip simple honorifics so "Dr. John Smith" yields "John"
    parts = [p for p in cleaned.split() if p]
    if not parts:
        return ""
    if len(parts) > 1 and parts[0].lower().rstrip(".") in {"mr", "mrs", "ms", "dr", "prof"}:
        return parts[1].strip(",")
    return parts[0].strip(",")


def _first_csv(value: str | None) -> str:
    if not value:
        return ""
    return value.split(",")[0].strip()


def _fmt(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value).strip()


def build_lead_context(result: Result, account: EmailAccount | None = None) -> dict[str, str]:
    """Build the lowercase token -> string lookup dict for a lead Result."""
    primary_email = extract_primary_email(result.email) or ""
    raw_soc = getattr(result, "social_enrichment_json", None)
    soc = raw_soc if isinstance(raw_soc, dict) else {}
    fb = soc.get("facebook") if isinstance(soc.get("facebook"), dict) else {}
    ig = soc.get("instagram") if isinstance(soc.get("instagram"), dict) else {}
    li = soc.get("linkedin") if isinstance(soc.get("linkedin"), dict) else {}
    return {
        "name": _fmt(result.name),
        "category": _fmt(result.category),
        "website": _fmt(result.website),
        "rating": _fmt(result.rating),
        "reviews_count": _fmt(result.reviews_count),
        "decision_maker": _fmt(result.decision_maker),
        "decision_maker_first_name": _derive_first_name(result.decision_maker),
        "email": primary_email,
        "phone": _first_csv(result.phone),
        "mobile_phone": _first_csv(result.mobile_phone),
        "address": _fmt(result.address),
        "city": _fmt(result.city),
        "state": _fmt(result.state),
        "country": _fmt(result.country),
        "zip_code": _fmt(result.zip_code),
        "sentiment_label": _fmt(result.sentiment_label),
        "pain_points": _fmt(result.pain_points),
        "tech_stack": _fmt(result.tech_stack),
        "is_unclaimed": _fmt(result.is_unclaimed),
        "tags": _fmt(result.tags),
        "ai_icebreaker": _fmt(result.ai_icebreaker),
        "facebook": _fmt(result.facebook),
        "instagram": _fmt(result.instagram),
        "linkedin": _fmt(result.linkedin),
        "twitter": _fmt(result.twitter),
        "youtube": _fmt(result.youtube),
        "tiktok": _fmt(result.tiktok),
        "fb_bio": _fmt(fb.get("bio")),
        "fb_followers": _fmt(fb.get("followers")),
        "fb_category": _fmt(fb.get("category")),
        "fb_latest_post": _fmt(fb.get("latestPostDate")),
        "ig_bio": _fmt(ig.get("bio")),
        "ig_followers": _fmt(ig.get("followers")),
        "ig_posts_count": _fmt(ig.get("postsCount")),
        "li_headline": _fmt(li.get("headline")),
        "li_industry": _fmt(li.get("industry")),
        "li_employees": _fmt(li.get("employees")),
        "li_followers": _fmt(li.get("followers")),
        "sender_name": _fmt(account.sender_name or account.email_address) if account else "",
        "sender_email": _fmt(account.email_address) if account else "",
    }


def apply_spintax(template: str, *, seed: str | int | None = None) -> str:
    """Resolve `{option A|option B|option C}` spintax blocks cleanly.

    Runs after token replacement so `{{token}}` / `{{token|fallback}}` are never
    touched. Supports nested spintax and optional deterministic seeding for
    consistent previews.
    """
    if not template or "{" not in template or "|" not in template:
        return template
    rng = random.Random(seed) if seed is not None else random.Random()
    out = template
    for _ in range(10):
        new_out = _SPINTAX_RE.sub(lambda m: rng.choice(m.group(1).split("|")), out)
        if new_out == out:
            break
        out = new_out
    return out


def render_template(
    template: str | None,
    context: dict[str, str],
    *,
    escape_html: bool = False,
    resolve_spintax: bool = True,
    spintax_seed: str | int | None = None,
) -> str:
    """Replace `{{token}}` / `{{token|fallback}}` placeholders and `{a|b}` spintax."""
    if not template:
        return ""

    norm_ctx = {k.lower(): ("" if v is None else str(v)) for k, v in context.items()}

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        fallback = match.group(2)
        value = norm_ctx.get(key, "")
        if not value:
            value = fallback.strip() if fallback is not None else ""
        return html.escape(value, quote=True) if escape_html else value

    rendered = _TOKEN_RE.sub(_replace, template)
    if resolve_spintax:
        rendered = apply_spintax(rendered, seed=spintax_seed)
    return rendered
