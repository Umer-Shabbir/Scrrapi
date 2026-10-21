// Dynamic Condition rule catalog mirroring backend/app/marketing/conditions.py.
// Controls which rule options appear in the Condition inspector based on
// whichever parent node(s) are wired into the Condition node.

import type { AutomationNodeType, ConditionRuleType } from "../../types";

export interface ConditionRuleMeta {
  key: ConditionRuleType;
  label: string;
  needsField?: boolean;
  defaultField?: string;
  valueKind?: "text" | "number" | "select";
  valueLabel?: string;
  valueOptions?: { value: string; label: string }[];
  defaultValue?: string;
  placeholder?: string;
  supportsReplyWait?: boolean;
}

const LEAD_STATUS_OPTIONS = [
  { value: "open", label: "open" },
  { value: "claimed", label: "claimed" },
  { value: "closed", label: "closed" },
];

const SENTIMENT_OPTIONS = [
  { value: "Positive", label: "Positive" },
  { value: "Neutral", label: "Neutral" },
  { value: "Mixed", label: "Mixed" },
  { value: "Negative", label: "Negative" },
];

const VARIANT_OPTIONS = [
  { value: "a", label: "Variant A" },
  { value: "b", label: "Variant B" },
];

const AUDIT_ISSUE_OPTIONS = [
  { value: "no-ssl", label: "No SSL / HTTPS (no-ssl)" },
  { value: "slow-site", label: "Slow Load (slow-site)" },
  { value: "not-mobile-friendly", label: "Missing Mobile Viewport (not-mobile-friendly)" },
  { value: "no-analytics", label: "No Analytics Pixel (no-analytics)" },
  { value: "no-meta-pixel", label: "No Meta/FB Pixel (no-meta-pixel)" },
  { value: "no-booking-form", label: "No Contact/Booking Form (no-booking-form)" },
  { value: "broken-site", label: "Site Unreachable (broken-site)" },
  { value: "no-website", label: "No Website (no-website)" },
];

export const CONDITION_RULE_META: Record<ConditionRuleType, ConditionRuleMeta> = {
  // Email / Reply
  has_replied: { key: "has_replied", label: "Lead Has Replied", supportsReplyWait: true },
  not_replied: { key: "not_replied", label: "Lead Did NOT Reply", supportsReplyWait: true },
  has_bounced: { key: "has_bounced", label: "Email Bounced" },
  reply_contains: {
    key: "reply_contains",
    label: "Latest Reply Contains Text",
    valueKind: "text",
    valueLabel: "Keyword / Phrase",
    placeholder: "e.g. interested, pricing, call me",
    supportsReplyWait: true,
  },
  email_sent_ok: { key: "email_sent_ok", label: "Last Email Sent Successfully" },
  email_send_failed: { key: "email_send_failed", label: "Last Email Send Failed" },
  emails_sent_gte: {
    key: "emails_sent_gte",
    label: "Emails Sent to Lead ≥ Count",
    valueKind: "number",
    valueLabel: "Minimum Emails Sent",
    defaultValue: "1",
  },
  // Webhook
  webhook_succeeded: { key: "webhook_succeeded", label: "Webhook Succeeded (HTTP 2xx/3xx)" },
  webhook_failed: { key: "webhook_failed", label: "Webhook Failed (4xx/5xx or Error)" },
  webhook_status_equals: {
    key: "webhook_status_equals",
    label: "Webhook HTTP Status Equals",
    valueKind: "number",
    valueLabel: "HTTP Status Code",
    defaultValue: "200",
  },
  webhook_response_contains: {
    key: "webhook_response_contains",
    label: "Webhook Response Contains Text",
    valueKind: "text",
    valueLabel: "Response Substring",
    placeholder: 'e.g. "ok":true',
  },
  // Generic parent outcomes
  parent_enriched: { key: "parent_enriched", label: "Previous Step Succeeded / Found Data" },
  parent_skipped: { key: "parent_skipped", label: "Previous Step Skipped / No Match" },
  parent_failed: { key: "parent_failed", label: "Previous Step Failed" },
  social_needs_reauth: { key: "social_needs_reauth", label: "Social Account Needs Re-login" },
  social_rate_limited: { key: "social_rate_limited", label: "Social Account Rate Limited" },
  // Specialized enrichment outcomes
  email_is_generic: { key: "email_is_generic", label: "Email is Missing or Generic (info@, sales@)" },
  email_is_personal: { key: "email_is_personal", label: "Email is Direct Personal Address" },
  mx_valid: { key: "mx_valid", label: "Email Domain Has Valid MX Record" },
  mx_invalid: { key: "mx_invalid", label: "Email Invalid or Missing MX Record" },
  site_audit_has_issue: {
    key: "site_audit_has_issue",
    label: "Site Audit Found Specific Issue",
    valueKind: "select",
    valueLabel: "Audit Issue",
    valueOptions: AUDIT_ISSUE_OPTIONS,
    defaultValue: "no-ssl",
  },
  site_audit_passed: { key: "site_audit_passed", label: "Site Audit Passed (No Issues)" },
  ai_qualified: { key: "ai_qualified", label: "AI Qualifier Marked FIT" },
  ai_disqualified: { key: "ai_disqualified", label: "AI Qualifier Marked NO FIT" },
  // A/B
  in_variant: {
    key: "in_variant",
    label: "Lead is in A/B Variant",
    valueKind: "select",
    valueLabel: "Variant",
    valueOptions: VARIANT_OPTIONS,
    defaultValue: "a",
  },
  // General lead data
  has_field: { key: "has_field", label: "Lead Has Field", needsField: true, defaultField: "website" },
  field_empty: { key: "field_empty", label: "Lead Field is Empty / Missing", needsField: true, defaultField: "email" },
  field_contains: {
    key: "field_contains",
    label: "Lead Field Contains Text",
    needsField: true,
    defaultField: "tech_stack",
    valueKind: "text",
    valueLabel: "Contains Text",
    placeholder: "e.g. Shopify, WordPress, Austin",
  },
  field_equals: {
    key: "field_equals",
    label: "Lead Field Equals (Exact)",
    needsField: true,
    defaultField: "city",
    valueKind: "text",
    valueLabel: "Exact Value",
    placeholder: "e.g. Austin",
  },
  tag_contains: {
    key: "tag_contains",
    label: "Lead Has Tag",
    valueKind: "text",
    valueLabel: "Tag Name",
    placeholder: "e.g. vip, replied, email-valid",
  },
  tag_not_contains: {
    key: "tag_not_contains",
    label: "Lead Does NOT Have Tag",
    valueKind: "text",
    valueLabel: "Tag Name",
    placeholder: "e.g. do-not-contact",
  },
  status_equals: {
    key: "status_equals",
    label: "Lead Status Equals",
    valueKind: "select",
    valueLabel: "Status",
    valueOptions: LEAD_STATUS_OPTIONS,
    defaultValue: "open",
  },
  is_unclaimed: { key: "is_unclaimed", label: "Google Listing is Unclaimed" },
  is_suppressed: { key: "is_suppressed", label: "Lead is Marked Suppressed" },
  rating_gte: {
    key: "rating_gte",
    label: "Rating ≥ Threshold",
    valueKind: "number",
    valueLabel: "Minimum Rating",
    defaultValue: "4.0",
  },
  rating_lte: {
    key: "rating_lte",
    label: "Rating ≤ Threshold",
    valueKind: "number",
    valueLabel: "Maximum Rating",
    defaultValue: "3.5",
  },
  reviews_gte: {
    key: "reviews_gte",
    label: "Reviews Count ≥ Threshold",
    valueKind: "number",
    valueLabel: "Minimum Reviews",
    defaultValue: "20",
  },
  score_gte: {
    key: "score_gte",
    label: "Lead Score ≥ Threshold",
    valueKind: "number",
    valueLabel: "Minimum Score",
    defaultValue: "60",
  },
  score_lte: {
    key: "score_lte",
    label: "Lead Score ≤ Threshold",
    valueKind: "number",
    valueLabel: "Maximum Score",
    defaultValue: "40",
  },
  sentiment_equals: {
    key: "sentiment_equals",
    label: "Review Sentiment Equals",
    valueKind: "select",
    valueLabel: "Sentiment",
    valueOptions: SENTIMENT_OPTIONS,
    defaultValue: "Positive",
  },
};

export const GENERAL_LEAD_RULES: ConditionRuleType[] = [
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
];

export const RULES_BY_PARENT_TYPE: Record<AutomationNodeType, ConditionRuleType[]> = {
  start: GENERAL_LEAD_RULES,
  schedule_trigger: GENERAL_LEAD_RULES,
  update_lead: GENERAL_LEAD_RULES,
  lead_score_op: ["score_gte", "score_lte", "parent_enriched", "parent_skipped", "tag_contains"],
  send_whatsapp: [
    "has_replied",
    "not_replied",
    "reply_contains",
    "parent_enriched",
    "parent_skipped",
    "parent_failed",
    "tag_contains",
  ],
  social_dm: ["parent_enriched", "parent_skipped", "parent_failed", "tag_contains", "has_field"],
  sheets_append: ["parent_enriched", "parent_skipped", "parent_failed", "tag_contains"],
  condition: GENERAL_LEAD_RULES,
  stop: GENERAL_LEAD_RULES,
  move_to_lead_set: ["parent_enriched", "parent_failed", "tag_contains", "status_equals"],
  send_gmail: [
    "has_replied",
    "not_replied",
    "has_bounced",
    "reply_contains",
    "email_sent_ok",
    "email_send_failed",
    "emails_sent_gte",
    "in_variant",
  ],
  send_smtp: [
    "has_replied",
    "not_replied",
    "has_bounced",
    "reply_contains",
    "email_sent_ok",
    "email_send_failed",
    "emails_sent_gte",
    "in_variant",
  ],
  delay: [
    "has_replied",
    "not_replied",
    "has_bounced",
    "reply_contains",
    "emails_sent_gte",
    "in_variant",
  ],
  ab_split: ["in_variant", "has_replied", "has_bounced"],
  webhook: [
    "webhook_succeeded",
    "webhook_failed",
    "webhook_status_equals",
    "webhook_response_contains",
    "has_field",
    "field_contains",
    "tag_contains",
  ],
  find_website: ["parent_enriched", "parent_skipped", "has_field", "field_empty", "field_contains"],
  deep_crawl: ["parent_enriched", "parent_skipped", "has_field", "field_empty"],
  registry_lookup: ["parent_enriched", "parent_skipped", "has_field", "field_contains"],
  xray_lookup: ["parent_enriched", "parent_skipped", "has_field", "field_contains"],
  pattern_verify: ["parent_enriched", "parent_skipped", "tag_contains", "has_field"],
  waterfall_enrich: ["parent_enriched", "parent_skipped", "has_field", "field_empty"],
  check_generic_email: ["email_is_generic", "email_is_personal", "has_field"],
  verify_email_mx: ["mx_valid", "mx_invalid", "has_field"],
  tech_fingerprint: ["parent_enriched", "parent_skipped", "field_contains", "has_field"],
  site_audit: [
    "site_audit_has_issue",
    "site_audit_passed",
    "parent_enriched",
    "parent_skipped",
    "tag_contains",
  ],
  clean_data: ["parent_enriched", "parent_skipped", "has_field", "field_contains"],
  ai_icebreaker: ["parent_enriched", "parent_skipped", "has_field", "field_contains"],
  ai_qualifier: ["ai_qualified", "ai_disqualified", "tag_contains", "field_contains"],
  push_crm: ["parent_enriched", "parent_skipped", "parent_failed", "tag_contains"],
  facebook_scraper: [
    "parent_enriched",
    "parent_skipped",
    "parent_failed",
    "social_needs_reauth",
    "social_rate_limited",
    "has_field",
    "field_empty",
  ],
  instagram_scraper: [
    "parent_enriched",
    "parent_skipped",
    "parent_failed",
    "social_needs_reauth",
    "social_rate_limited",
    "has_field",
    "field_empty",
  ],
  linkedin_scraper: [
    "parent_enriched",
    "parent_skipped",
    "parent_failed",
    "social_needs_reauth",
    "social_rate_limited",
    "has_field",
    "field_empty",
  ],
};

export const DEFAULT_FIELD_BY_PARENT: Partial<Record<AutomationNodeType, string>> = {
  find_website: "website",
  deep_crawl: "email",
  registry_lookup: "decision_maker",
  xray_lookup: "decision_maker",
  pattern_verify: "email",
  waterfall_enrich: "mobile_phone",
  check_generic_email: "email",
  verify_email_mx: "email",
  tech_fingerprint: "tech_stack",
  ai_icebreaker: "ai_icebreaker",
};

export function getRulesForParents(
  parentTypes: AutomationNodeType[],
  includeGeneral = false,
): ConditionRuleType[] {
  if (!parentTypes.length) return [...GENERAL_LEAD_RULES];
  const seen: ConditionRuleType[] = [];
  for (const pt of parentTypes) {
    for (const r of RULES_BY_PARENT_TYPE[pt] ?? GENERAL_LEAD_RULES) {
      if (!seen.includes(r)) seen.push(r);
    }
  }
  if (includeGeneral) {
    for (const r of GENERAL_LEAD_RULES) {
      if (!seen.includes(r)) seen.push(r);
    }
  }
  return seen;
}

export function describeConditionRule(
  ruleType: ConditionRuleType | undefined,
  field?: string,
  value?: string,
): string {
  const key = ruleType ?? "has_replied";
  const meta = CONDITION_RULE_META[key];
  if (!meta) return String(key);
  if (key === "has_field") return `Has ${field || "field"}?`;
  if (key === "field_empty") return `Missing ${field || "field"}?`;
  if (key === "field_contains") return `${field || "field"} contains "${value || ""}"`;
  if (key === "field_equals") return `${field || "field"} = "${value || ""}"`;
  if (key === "tag_contains") return `Has tag "${value || ""}"`;
  if (key === "tag_not_contains") return `No tag "${value || ""}"`;
  if (key === "reply_contains") return `Reply contains "${value || ""}"`;
  if (key === "webhook_status_equals") return `HTTP = ${value || "200"}`;
  if (key === "webhook_response_contains") return `Response has "${value || ""}"`;
  if (key === "site_audit_has_issue") return `Audit issue: ${value || "no-ssl"}`;
  if (key === "in_variant") return `Variant = ${(value || "a").toUpperCase()}`;
  if (key === "status_equals") return `Status = ${value || "open"}`;
  if (key === "sentiment_equals") return `Sentiment = ${value || "Positive"}`;
  if (key === "rating_gte") return `Rating ≥ ${value || "0"}`;
  if (key === "rating_lte") return `Rating ≤ ${value || "5"}`;
  if (key === "reviews_gte") return `Reviews ≥ ${value || "0"}`;
  if (key === "score_gte") return `Score ≥ ${value || "0"}`;
  if (key === "score_lte") return `Score ≤ ${value || "100"}`;
  if (key === "emails_sent_gte") return `Sent ≥ ${value || "1"}`;
  return meta.label;
}
