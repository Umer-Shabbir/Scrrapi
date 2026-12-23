// Visual custom filter rule builder for the Lead Sets table.
// Supports AND/OR combining across every Result column (plus virtual columns
// like "Any Social Profile", "Source Job", and computed "Lead Score"), with
// missing/present checks, text/numeric/date/boolean operators, and 1-click presets.

import AddIcon from "@mui/icons-material/Add";
import CloseIcon from "@mui/icons-material/Close";
import { color, font } from "../../theme/neobrutalist";
import type {
  LeadFacets,
  LeadFilterFieldType,
  LeadFilterMatch,
  LeadFilterOp,
  LeadFilterRule,
  LeadFilterSpec,
} from "../../types";
import { inputStyle } from "./leadSetColors";

export interface FilterFieldDef {
  key: string;
  label: string;
  group: string;
  type: LeadFilterFieldType;
  options?: { value: string; label: string }[];
  placeholder?: string;
}

export const FILTER_FIELDS: FilterFieldDef[] = [
  // Identity
  { key: "name", label: "Business Name", group: "Identity", type: "text", placeholder: "e.g. Plumbing" },
  { key: "category", label: "Category", group: "Identity", type: "text", placeholder: "e.g. Plumber" },
  {
    key: "status",
    label: "Lead Status",
    group: "Identity",
    type: "text",
    options: [
      { value: "open", label: "Open" },
      { value: "claimed", label: "Claimed" },
      { value: "closed", label: "Closed" },
    ],
  },
  { key: "tags", label: "Tags", group: "Identity", type: "text", placeholder: "e.g. vip" },
  { key: "job_name", label: "Source Job Name", group: "Identity", type: "text", placeholder: "e.g. Austin" },
  {
    key: "job_source",
    label: "Job Source",
    group: "Identity",
    type: "text",
    options: [
      { value: "google", label: "Google Maps" },
      { value: "bing", label: "Bing Maps" },
    ],
  },

  // Contact
  { key: "website", label: "Website", group: "Contact", type: "text", placeholder: "e.g. .com or shopify" },
  { key: "email", label: "Email", group: "Contact", type: "text", placeholder: "e.g. gmail.com" },
  { key: "phone", label: "Phone", group: "Contact", type: "text", placeholder: "e.g. 512" },
  { key: "mobile_phone", label: "Mobile Phone", group: "Contact", type: "text", placeholder: "e.g. 512" },
  { key: "decision_maker", label: "Decision Maker", group: "Contact", type: "text", placeholder: "e.g. Owner name" },
  { key: "email_source", label: "Email Source", group: "Contact", type: "text", placeholder: "e.g. site crawl" },
  { key: "phone_source", label: "Phone Source", group: "Contact", type: "text", placeholder: "e.g. maps listing" },

  // Location
  { key: "address", label: "Address", group: "Location", type: "text", placeholder: "e.g. Main St" },
  { key: "city", label: "City", group: "Location", type: "text", placeholder: "e.g. Austin" },
  { key: "state", label: "State / Region", group: "Location", type: "text", placeholder: "e.g. TX" },
  { key: "zip_code", label: "ZIP / Postal Code", group: "Location", type: "text", placeholder: "e.g. 78701" },
  { key: "country", label: "Country", group: "Location", type: "text", placeholder: "e.g. United States" },
  { key: "latitude", label: "Latitude", group: "Location", type: "number", placeholder: "e.g. 30.26" },
  { key: "longitude", label: "Longitude", group: "Location", type: "number", placeholder: "e.g. -97.74" },

  // Socials
  { key: "socials", label: "Any Social Profile", group: "Social Profiles", type: "socials", placeholder: "e.g. linkedin" },
  { key: "facebook", label: "Facebook", group: "Social Profiles", type: "text", placeholder: "URL or handle" },
  { key: "instagram", label: "Instagram", group: "Social Profiles", type: "text", placeholder: "URL or handle" },
  { key: "linkedin", label: "LinkedIn", group: "Social Profiles", type: "text", placeholder: "URL or handle" },
  { key: "twitter", label: "X / Twitter", group: "Social Profiles", type: "text", placeholder: "URL or handle" },
  { key: "youtube", label: "YouTube", group: "Social Profiles", type: "text", placeholder: "URL or handle" },
  { key: "tiktok", label: "TikTok", group: "Social Profiles", type: "text", placeholder: "URL or handle" },
  { key: "whatsapp", label: "WhatsApp", group: "Social Profiles", type: "text", placeholder: "URL or number" },
  { key: "other_socials", label: "Other Socials", group: "Social Profiles", type: "text", placeholder: "URL or platform" },

  // Quality & Enrichment
  { key: "score", label: "Lead Score", group: "Quality & Enrichment", type: "score", placeholder: "0–100" },
  { key: "rating", label: "Rating", group: "Quality & Enrichment", type: "number", placeholder: "0–5" },
  { key: "reviews_count", label: "Reviews Count", group: "Quality & Enrichment", type: "number", placeholder: "e.g. 25" },
  {
    key: "sentiment_label",
    label: "Sentiment",
    group: "Quality & Enrichment",
    type: "text",
    options: [
      { value: "Positive", label: "Positive" },
      { value: "Neutral", label: "Neutral" },
      { value: "Mixed", label: "Mixed" },
      { value: "Negative", label: "Negative" },
    ],
  },
  { key: "sentiment_score", label: "Sentiment Score", group: "Quality & Enrichment", type: "number", placeholder: "0.0–1.0" },
  { key: "pain_points", label: "Pain Points", group: "Quality & Enrichment", type: "text", placeholder: "keyword…" },
  { key: "ai_icebreaker", label: "AI Icebreaker", group: "Quality & Enrichment", type: "text", placeholder: "keyword…" },
  { key: "tech_stack", label: "Tech Stack", group: "Quality & Enrichment", type: "text", placeholder: "e.g. WordPress" },
  { key: "is_unclaimed", label: "Unclaimed GBP", group: "Quality & Enrichment", type: "boolean" },
  { key: "suppressed", label: "Suppressed", group: "Quality & Enrichment", type: "boolean" },
  { key: "scraped_at", label: "Scraped Date", group: "Quality & Enrichment", type: "date" },
];

const FIELD_MAP = new Map(FILTER_FIELDS.map((f) => [f.key, f]));
const FIELD_GROUPS = Array.from(new Set(FILTER_FIELDS.map((f) => f.group)));

export const OPS_BY_TYPE: Record<LeadFilterFieldType, { value: LeadFilterOp; label: string }[]> = {
  text: [
    { value: "is_empty", label: "is missing (empty)" },
    { value: "is_not_empty", label: "has value" },
    { value: "contains", label: "contains" },
    { value: "not_contains", label: "does not contain" },
    { value: "equals", label: "equals" },
    { value: "not_equals", label: "does not equal" },
    { value: "starts_with", label: "starts with" },
    { value: "ends_with", label: "ends with" },
  ],
  socials: [
    { value: "is_empty", label: "is missing (none)" },
    { value: "is_not_empty", label: "has any profile" },
    { value: "contains", label: "contains" },
    { value: "not_contains", label: "does not contain" },
  ],
  number: [
    { value: "is_empty", label: "is missing (empty)" },
    { value: "is_not_empty", label: "has value" },
    { value: "gte", label: "≥ (at least)" },
    { value: "lte", label: "≤ (at most)" },
    { value: "gt", label: "> (greater than)" },
    { value: "lt", label: "< (less than)" },
    { value: "eq", label: "= (equals)" },
    { value: "neq", label: "≠ (not equal)" },
  ],
  score: [
    { value: "gte", label: "≥ (at least)" },
    { value: "lte", label: "≤ (at most)" },
    { value: "gt", label: "> (greater than)" },
    { value: "lt", label: "< (less than)" },
    { value: "eq", label: "= (equals)" },
    { value: "neq", label: "≠ (not equal)" },
  ],
  boolean: [
    { value: "is_true", label: "is yes (true)" },
    { value: "is_false", label: "is no (false)" },
    { value: "is_empty", label: "is unknown (null)" },
    { value: "is_not_empty", label: "has value" },
  ],
  date: [
    { value: "after", label: "on or after" },
    { value: "before", label: "on or before" },
    { value: "on", label: "on date" },
    { value: "is_empty", label: "is missing" },
    { value: "is_not_empty", label: "has value" },
  ],
};

const VALUELESS_OPS = new Set<LeadFilterOp>(["is_empty", "is_not_empty", "is_true", "is_false"]);

export const EMPTY_FILTER_SPEC: LeadFilterSpec = {
  match: "all",
  rules: [],
};

let ruleCounter = 1;
export function makeRule(field = "website", op?: LeadFilterOp, value = ""): LeadFilterRule {
  const def = FIELD_MAP.get(field) ?? FILTER_FIELDS[0];
  const ops = OPS_BY_TYPE[def.type];
  const chosenOp = op && ops.some((o) => o.value === op) ? op : ops[0].value;
  return {
    id: `r_${Date.now()}_${ruleCounter++}`,
    field: def.key,
    op: chosenOp,
    value,
  };
}

export function isRuleComplete(rule: LeadFilterRule): boolean {
  if (VALUELESS_OPS.has(rule.op)) return true;
  return rule.value.trim().length > 0;
}

export function getCompleteRules(spec: LeadFilterSpec): LeadFilterRule[] {
  return spec.rules.filter(isRuleComplete);
}

export function serializeFilterSpec(spec: LeadFilterSpec): string | null {
  const complete = getCompleteRules(spec);
  if (complete.length === 0) return null;
  return JSON.stringify({
    match: spec.match,
    rules: complete.map((r) => ({
      field: r.field,
      op: r.op,
      ...(VALUELESS_OPS.has(r.op) ? {} : { value: r.value.trim() }),
    })),
  });
}

export function formatRuleChip(rule: LeadFilterRule): string {
  const def = FIELD_MAP.get(rule.field);
  const fieldLabel = def?.label ?? rule.field;
  switch (rule.op) {
    case "is_empty":
      return `${fieldLabel}: Missing`;
    case "is_not_empty":
      return `${fieldLabel}: Present`;
    case "is_true":
      return `${fieldLabel}: Yes`;
    case "is_false":
      return `${fieldLabel}: No`;
    case "contains":
      return `${fieldLabel} contains "${rule.value}"`;
    case "not_contains":
      return `${fieldLabel} excludes "${rule.value}"`;
    case "equals":
    case "eq":
      return `${fieldLabel} = ${rule.value}`;
    case "not_equals":
    case "neq":
      return `${fieldLabel} ≠ ${rule.value}`;
    case "starts_with":
      return `${fieldLabel} starts "${rule.value}"`;
    case "ends_with":
      return `${fieldLabel} ends "${rule.value}"`;
    case "gt":
      return `${fieldLabel} > ${rule.value}`;
    case "gte":
      return `${fieldLabel} ≥ ${rule.value}`;
    case "lt":
      return `${fieldLabel} < ${rule.value}`;
    case "lte":
      return `${fieldLabel} ≤ ${rule.value}`;
    case "after":
      return `${fieldLabel} ≥ ${rule.value}`;
    case "before":
      return `${fieldLabel} ≤ ${rule.value}`;
    case "on":
      return `${fieldLabel} on ${rule.value}`;
    default:
      return `${fieldLabel} ${rule.op} ${rule.value}`;
  }
}

interface FilterPreset {
  label: string;
  match: LeadFilterMatch;
  rules: { field: string; op: LeadFilterOp; value?: string }[];
}

const FILTER_PRESETS: FilterPreset[] = [
  { label: "No Website", match: "all", rules: [{ field: "website", op: "is_empty" }] },
  { label: "No Address", match: "all", rules: [{ field: "address", op: "is_empty" }] },
  { label: "No Web + Has Phone", match: "all", rules: [{ field: "website", op: "is_empty" }, { field: "phone", op: "is_not_empty" }] },
  { label: "Web + Email + Phone", match: "all", rules: [{ field: "website", op: "is_not_empty" }, { field: "email", op: "is_not_empty" }, { field: "phone", op: "is_not_empty" }] },
  { label: "Missing Email or Phone", match: "any", rules: [{ field: "email", op: "is_empty" }, { field: "phone", op: "is_empty" }] },
  { label: "No Contact Info", match: "all", rules: [{ field: "email", op: "is_empty" }, { field: "phone", op: "is_empty" }, { field: "mobile_phone", op: "is_empty" }] },
  { label: "Hot (Score ≥ 70)", match: "all", rules: [{ field: "score", op: "gte", value: "70" }] },
];

interface Props {
  spec: LeadFilterSpec;
  onChange: (next: LeadFilterSpec) => void;
  facets?: LeadFacets;
}

export default function LeadFilterBuilder({ spec, onChange, facets }: Props) {
  const updateRule = (id: string, patch: Partial<LeadFilterRule>) => {
    onChange({
      ...spec,
      rules: spec.rules.map((r) => {
        if (r.id !== id) return r;
        const next = { ...r, ...patch };
        if (patch.field && patch.field !== r.field) {
          const def = FIELD_MAP.get(patch.field) ?? FILTER_FIELDS[0];
          const allowedOps = OPS_BY_TYPE[def.type];
          if (!allowedOps.some((o) => o.value === next.op)) {
            next.op = allowedOps[0].value;
          }
          next.value = "";
        }
        if (patch.op && VALUELESS_OPS.has(patch.op)) {
          next.value = "";
        }
        return next;
      }),
    });
  };

  const removeRule = (id: string) => {
    onChange({ ...spec, rules: spec.rules.filter((r) => r.id !== id) });
  };

  const addRule = (field = "website", op: LeadFilterOp = "is_empty") => {
    onChange({ ...spec, rules: [...spec.rules, makeRule(field, op)] });
  };

  const applyPreset = (preset: FilterPreset) => {
    onChange({
      match: preset.match,
      rules: preset.rules.map((r) => makeRule(r.field, r.op, r.value ?? "")),
    });
  };

  const renderValueInput = (rule: LeadFilterRule, def: FilterFieldDef) => {
    if (VALUELESS_OPS.has(rule.op)) {
      return (
        <div
          style={{
            height: 34,
            display: "flex",
            alignItems: "center",
            padding: "0 10px",
            border: `2px dashed ${color.rule}`,
            background: color.sand,
            fontFamily: font.body,
            fontSize: 11.5,
            color: color.ink60,
          }}
        >
          No value needed
        </div>
      );
    }

    if (def.options) {
      return (
        <select
          value={rule.value}
          onChange={(e) => updateRule(rule.id, { value: e.target.value })}
          style={{ ...inputStyle, height: 34, padding: "0 8px", fontSize: 12 }}
        >
          <option value="">Choose value…</option>
          {def.options.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      );
    }

    if (def.type === "number" || def.type === "score") {
      return (
        <input
          type="number"
          step={def.key === "rating" || def.key === "sentiment_score" ? "0.1" : "any"}
          value={rule.value}
          onChange={(e) => updateRule(rule.id, { value: e.target.value })}
          placeholder={def.placeholder ?? "Enter number"}
          style={{ ...inputStyle, height: 34, padding: "0 8px", fontSize: 12 }}
        />
      );
    }

    if (def.type === "date") {
      return (
        <input
          type="date"
          value={rule.value}
          onChange={(e) => updateRule(rule.id, { value: e.target.value })}
          style={{ ...inputStyle, height: 34, padding: "0 8px", fontSize: 12 }}
        />
      );
    }

    const listId =
      rule.field === "category"
        ? "lfb-cat"
        : rule.field === "city"
          ? "lfb-city"
          : rule.field === "state"
            ? "lfb-state"
            : rule.field === "tags"
              ? "lfb-tags"
              : rule.field === "job_name"
                ? "lfb-jobs"
                : undefined;

    return (
      <input
        list={listId}
        value={rule.value}
        onChange={(e) => updateRule(rule.id, { value: e.target.value })}
        placeholder={def.placeholder ?? "Enter value…"}
        style={{ ...inputStyle, height: 34, padding: "0 8px", fontSize: 12 }}
      />
    );
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {/* Shared datalists for smart suggestions */}
      <datalist id="lfb-cat">
        {(facets?.categories ?? []).map((c) => <option key={c} value={c} />)}
      </datalist>
      <datalist id="lfb-city">
        {(facets?.cities ?? []).map((c) => <option key={c} value={c} />)}
      </datalist>
      <datalist id="lfb-state">
        {(facets?.states ?? []).map((s) => <option key={s} value={s} />)}
      </datalist>
      <datalist id="lfb-tags">
        {(facets?.tags ?? []).map((t) => <option key={t} value={t} />)}
      </datalist>
      <datalist id="lfb-jobs">
        {(facets?.jobs ?? []).map((j) =>
          j.name ? <option key={j.id} value={j.name} /> : null,
        )}
      </datalist>

      {/* Header + Match Toggle */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
            Custom Column Rules
          </span>
          <div style={{ display: "inline-flex", border: `2px solid ${color.ink}` }}>
            {(
              [
                ["all", "Match ALL (AND)"],
                ["any", "Match ANY (OR)"],
              ] as [LeadFilterMatch, string][]
            ).map(([mode, label]) => {
              const active = spec.match === mode;
              return (
                <button
                  key={mode}
                  type="button"
                  onClick={() => onChange({ ...spec, match: mode })}
                  style={{
                    height: 26,
                    padding: "0 10px",
                    border: "none",
                    background: active ? color.ink : color.white,
                    color: active ? color.white : color.ink,
                    fontFamily: font.body,
                    fontWeight: 700,
                    fontSize: 10,
                    textTransform: "uppercase",
                    cursor: "pointer",
                  }}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <button
            type="button"
            onClick={() => addRule("website", "is_empty")}
            style={{
              height: 28,
              padding: "0 10px",
              border: `2px solid ${color.ink}`,
              background: color.yellow,
              color: color.ink,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 10.5,
              textTransform: "uppercase",
              cursor: "pointer",
              display: "inline-flex",
              alignItems: "center",
              gap: 4,
            }}
          >
            <AddIcon sx={{ fontSize: 14 }} /> Add Rule
          </button>
          {spec.rules.length > 0 && (
            <button
              type="button"
              onClick={() => onChange(EMPTY_FILTER_SPEC)}
              style={{
                height: 28,
                padding: "0 10px",
                border: `2px solid ${color.ink}`,
                background: color.sand,
                color: color.ink,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 10.5,
                textTransform: "uppercase",
                cursor: "pointer",
              }}
            >
              Clear Rules
            </button>
          )}
        </div>
      </div>

      {/* 1-Click Presets */}
      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
        <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 9.5, color: color.ink60, textTransform: "uppercase" }}>
          Presets:
        </span>
        {FILTER_PRESETS.map((preset) => (
          <button
            key={preset.label}
            type="button"
            onClick={() => applyPreset(preset)}
            style={{
              height: 24,
              padding: "0 8px",
              border: `1.5px solid ${color.ink}`,
              background: color.sand,
              color: color.ink,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 10,
              cursor: "pointer",
            }}
          >
            {preset.label}
          </button>
        ))}
      </div>

      {/* Rule Rows */}
      {spec.rules.length === 0 ? (
        <div
          style={{
            border: `2px dashed ${color.rule}`,
            padding: "12px 14px",
            background: color.bg,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 10,
            flexWrap: "wrap",
          }}
        >
          <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
            No custom rules yet. Filter by any column — e.g. missing website, missing address, must have email + phone, rating ≥ 4.5, etc.
          </span>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <button
              type="button"
              onClick={() => addRule("website", "is_empty")}
              style={{ height: 26, padding: "0 9px", border: `2px solid ${color.ink}`, background: color.white, fontFamily: font.body, fontWeight: 700, fontSize: 10.5, cursor: "pointer", color: color.ink }}
            >
              + Missing Column
            </button>
            <button
              type="button"
              onClick={() => addRule("email", "is_not_empty")}
              style={{ height: 26, padding: "0 9px", border: `2px solid ${color.ink}`, background: color.white, fontFamily: font.body, fontWeight: 700, fontSize: 10.5, cursor: "pointer", color: color.ink }}
            >
              + Has Column
            </button>
          </div>
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {spec.rules.map((rule, idx) => {
            const def = FIELD_MAP.get(rule.field) ?? FILTER_FIELDS[0];
            const ops = OPS_BY_TYPE[def.type];
            const incomplete = !isRuleComplete(rule);
            return (
              <div
                key={rule.id}
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: 6,
                  alignItems: "center",
                  background: incomplete ? "#fff9e6" : color.bg,
                  border: `2px solid ${incomplete ? color.pink : color.ink}`,
                  padding: 6,
                }}
              >
                <span
                  style={{
                    width: 48,
                    flexShrink: 0,
                    fontFamily: font.mono,
                    fontWeight: 700,
                    fontSize: 10.5,
                    color: color.ink60,
                    textTransform: "uppercase",
                    textAlign: "center",
                  }}
                >
                  {idx === 0 ? "WHERE" : spec.match === "any" ? "OR" : "AND"}
                </span>

                <select
                  aria-label="Filter column"
                  value={rule.field}
                  onChange={(e) => updateRule(rule.id, { field: e.target.value })}
                  style={{ ...inputStyle, width: "auto", flex: "1 1 160px", height: 34, padding: "0 8px", fontSize: 12, fontWeight: 700 }}
                >
                  {FIELD_GROUPS.map((group) => (
                    <optgroup key={group} label={group}>
                      {FILTER_FIELDS.filter((f) => f.group === group).map((f) => (
                        <option key={f.key} value={f.key}>
                          {f.label}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>

                <select
                  aria-label="Filter operator"
                  value={rule.op}
                  onChange={(e) => updateRule(rule.id, { op: e.target.value as LeadFilterOp })}
                  style={{ ...inputStyle, width: "auto", flex: "1 1 160px", height: 34, padding: "0 8px", fontSize: 12 }}
                >
                  {ops.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>

                <div style={{ flex: "1 1 150px", minWidth: 130 }}>
                  {renderValueInput(rule, def)}
                </div>

                <button
                  type="button"
                  title="Remove rule"
                  aria-label="Remove rule"
                  onClick={() => removeRule(rule.id)}
                  style={{
                    width: 34,
                    height: 34,
                    flexShrink: 0,
                    display: "grid",
                    placeItems: "center",
                    border: `2px solid ${color.ink}`,
                    background: color.white,
                    color: color.ink,
                    cursor: "pointer",
                  }}
                >
                  <CloseIcon sx={{ fontSize: 16 }} />
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
