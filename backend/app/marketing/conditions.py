"""Canonical catalog of dynamic Condition rules keyed by parent workflow node type."""

from __future__ import annotations

from typing import Any

CONDITION_RULE_TYPES = (
    # Reply & Email node outcomes
    "has_replied",
    "not_replied",
    "has_bounced",
    "reply_contains",
    "email_sent_ok",
    "email_send_failed",
    "emails_sent_gte",
    # Webhook outcomes
    "webhook_succeeded",
    "webhook_failed",
    "webhook_status_equals",
    "webhook_response_contains",
    # Generic parent enrichment outcomes
    "parent_enriched",
    "parent_skipped",
    "parent_failed",
    # Social scraper session outcomes
    "social_needs_reauth",
    "social_rate_limited",
    # Specialized enrichment outcomes
    "email_is_generic",
    "email_is_personal",
    "mx_valid",
    "mx_invalid",
    "site_audit_has_issue",
    "site_audit_passed",
    "ai_qualified",
    "ai_disqualified",
    # A/B split
    "in_variant",
    # General lead fields & scoring
    "has_field",
    "field_empty",
    "field_contains",
    "field_equals",
    "tag_contains",
    "tag_not_contains",
    "status_equals",
    "is_unclaimed",
    "is_suppressed",
    "rating_gte",
    "rating_lte",
    "reviews_gte",
    "score_gte",
    "score_lte",
    "sentiment_equals",
)

FIELD_REQUIRED_RULES = frozenset(
    {"has_field", "field_empty", "field_contains", "field_equals"}
)

NUMERIC_VALUE_RULES = frozenset(
    {
        "rating_gte",
        "rating_lte",
        "reviews_gte",
        "score_gte",
        "score_lte",
        "emails_sent_gte",
        "webhook_status_equals",
    }
)

ALLOWED_LEAD_CONDITION_FIELDS = frozenset(
    {
        "name",
        "email",
        "phone",
        "mobile_phone",
        "website",
        "decision_maker",
        "address",
        "city",
        "state",
        "country",
        "zip_code",
        "category",
        "pain_points",
        "ai_icebreaker",
        "tech_stack",
        "sentiment_label",
        "status",
        "email_source",
        "phone_source",
        "facebook",
        "instagram",
        "linkedin",
        "twitter",
        "youtube",
        "tiktok",
        "whatsapp",
        "other_socials",
        "tags",
    }
)

VALUE_REQUIRED_RULES = frozenset(
    {
        "field_contains",
        "field_equals",
        "tag_contains",
        "tag_not_contains",
        "status_equals",
        "sentiment_equals",
        "reply_contains",
        "webhook_status_equals",
        "webhook_response_contains",
        "site_audit_has_issue",
        "in_variant",
        "rating_gte",
        "rating_lte",
        "reviews_gte",
        "score_gte",
        "score_lte",
    }
)

REPLY_WAIT_RULES = frozenset({"has_replied", "not_replied", "reply_contains"})

# Exact allowed rules per immediate parent node type (source of truth shared with UI)
GENERAL_LEAD_RULES: tuple[str, ...] = (
    "has_field",
    "field_empty",
    "field_contains",
    "field_equals",
    "tag_contains",
    "tag_not_contains",
    "status_equals",
    "is_unclaimed",
    "is_suppressed",
    "rating_gte",
    "rating_lte",
    "reviews_gte",
    "score_gte",
    "score_lte",
    "sentiment_equals",
)

RULES_BY_PARENT_TYPE: dict[str, tuple[str, ...]] = {
    "start": GENERAL_LEAD_RULES,
    "schedule_trigger": GENERAL_LEAD_RULES,
    "update_lead": GENERAL_LEAD_RULES,
    "lead_score_op": (
        "score_gte",
        "score_lte",
        "parent_enriched",
        "parent_skipped",
        "tag_contains",
    ),
    "send_whatsapp": (
        "has_replied",
        "not_replied",
        "reply_contains",
        "parent_enriched",
        "parent_skipped",
        "parent_failed",
        "tag_contains",
    ),
    "social_dm": (
        "parent_enriched",
        "parent_skipped",
        "parent_failed",
        "tag_contains",
        "has_field",
    ),
    "sheets_append": ("parent_enriched", "parent_skipped", "parent_failed", "tag_contains"),
    "move_to_lead_set": ("parent_enriched", "parent_failed", "tag_contains", "status_equals"),
    "send_gmail": (
        "has_replied",
        "not_replied",
        "has_bounced",
        "reply_contains",
        "email_sent_ok",
        "email_send_failed",
        "emails_sent_gte",
        "in_variant",
    ),
    "send_smtp": (
        "has_replied",
        "not_replied",
        "has_bounced",
        "reply_contains",
        "email_sent_ok",
        "email_send_failed",
        "emails_sent_gte",
        "in_variant",
    ),
    "delay": (
        "has_replied",
        "not_replied",
        "has_bounced",
        "reply_contains",
        "emails_sent_gte",
        "in_variant",
    ),
    "ab_split": ("in_variant", "has_replied", "has_bounced"),
    "webhook": (
        "webhook_succeeded",
        "webhook_failed",
        "webhook_status_equals",
        "webhook_response_contains",
        "has_field",
        "field_contains",
        "tag_contains",
    ),
    "find_website": (
        "parent_enriched",
        "parent_skipped",
        "has_field",
        "field_empty",
        "field_contains",
    ),
    "deep_crawl": ("parent_enriched", "parent_skipped", "has_field", "field_empty"),
    "registry_lookup": ("parent_enriched", "parent_skipped", "has_field", "field_contains"),
    "xray_lookup": ("parent_enriched", "parent_skipped", "has_field", "field_contains"),
    "pattern_verify": ("parent_enriched", "parent_skipped", "tag_contains", "has_field"),
    "waterfall_enrich": ("parent_enriched", "parent_skipped", "has_field", "field_empty"),
    "check_generic_email": ("email_is_generic", "email_is_personal", "has_field"),
    "verify_email_mx": ("mx_valid", "mx_invalid", "has_field"),
    "tech_fingerprint": ("parent_enriched", "parent_skipped", "field_contains", "has_field"),
    "site_audit": (
        "site_audit_has_issue",
        "site_audit_passed",
        "parent_enriched",
        "parent_skipped",
        "tag_contains",
    ),
    "clean_data": ("parent_enriched", "parent_skipped", "has_field", "field_contains"),
    "ai_icebreaker": ("parent_enriched", "parent_skipped", "has_field", "field_contains"),
    "ai_qualifier": ("ai_qualified", "ai_disqualified", "tag_contains", "field_contains"),
    "push_crm": ("parent_enriched", "parent_skipped", "parent_failed", "tag_contains"),
    "facebook_scraper": (
        "parent_enriched",
        "parent_skipped",
        "parent_failed",
        "social_needs_reauth",
        "social_rate_limited",
        "has_field",
        "field_empty",
    ),
    "instagram_scraper": (
        "parent_enriched",
        "parent_skipped",
        "parent_failed",
        "social_needs_reauth",
        "social_rate_limited",
        "has_field",
        "field_empty",
    ),
    "linkedin_scraper": (
        "parent_enriched",
        "parent_skipped",
        "parent_failed",
        "social_needs_reauth",
        "social_rate_limited",
        "has_field",
        "field_empty",
    ),
}


def allowed_rules_for_parents(parent_types: list[str]) -> dict[str, Any]:
    """Return allowed rule keys for a list of connected parent node types."""
    if not parent_types:
        return {"parentTypes": [], "rules": list(GENERAL_LEAD_RULES)}
    seen: list[str] = []
    for ptype in parent_types:
        for rule in RULES_BY_PARENT_TYPE.get(ptype, GENERAL_LEAD_RULES):
            if rule not in seen:
                seen.append(rule)
    return {"parentTypes": parent_types, "rules": seen}
