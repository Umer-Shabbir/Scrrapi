// Professional expandable, sortable, multi-selectable table for Lead Sets.
// Double-click any row to toggle a compact inline summary strip; open the full
// LeadDetailDrawer for socials, sentiment/pain points, AI icebreaker, tech stack,
// provenance, and change history.

import { Fragment, useState } from "react";
import ArrowUpwardIcon from "@mui/icons-material/ArrowUpward";
import ArrowDownwardIcon from "@mui/icons-material/ArrowDownward";
import OpenInNewIcon from "@mui/icons-material/OpenInNew";
import CloseIcon from "@mui/icons-material/Close";
import NeoButton from "../neo/NeoButton";
import NeoCheckbox from "../neo/NeoCheckbox";
import { SkeletonTable } from "../neo/Skeleton";
import { color, font, shadow, textColor } from "../../theme/neobrutalist";
import type { LeadRow, LeadSet, LeadStatus } from "../../types";
import { setColorMeta } from "./leadSetColors";

export type LeadSortBy =
  | "scraped_at"
  | "name"
  | "category"
  | "city"
  | "state"
  | "rating"
  | "reviews_count"
  | "score"
  | "status"
  | "job_name";

interface ColumnDef {
  key: string;
  label: string;
  sortKey?: LeadSortBy;
  minWidth: number;
  optional?: boolean;
  defaultVisible?: boolean;
}

const COLUMNS: ColumnDef[] = [
  { key: "name", label: "Business", sortKey: "name", minWidth: 250, defaultVisible: true },
  { key: "category", label: "Category", sortKey: "category", minWidth: 140, defaultVisible: true },
  { key: "location", label: "Location", sortKey: "city", minWidth: 150, defaultVisible: true },
  { key: "contact", label: "Contact", minWidth: 230, defaultVisible: true },
  { key: "rating", label: "Rating", sortKey: "rating", minWidth: 110, defaultVisible: true },
  { key: "score", label: "Score", sortKey: "score", minWidth: 86, defaultVisible: true },
  { key: "status", label: "Status", sortKey: "status", minWidth: 105, defaultVisible: true },
  { key: "job", label: "Source Job", sortKey: "job_name", minWidth: 150, optional: true, defaultVisible: true },
  { key: "decisionMaker", label: "Decision Maker", minWidth: 160, optional: true },
  { key: "mobilePhone", label: "Mobile", minWidth: 140, optional: true },
  { key: "address", label: "Address", minWidth: 210, optional: true },
  { key: "zipCode", label: "ZIP", minWidth: 80, optional: true },
  { key: "country", label: "Country", minWidth: 100, optional: true },
  { key: "sentiment", label: "Sentiment", minWidth: 120, optional: true },
  { key: "painPoints", label: "Pain Points", minWidth: 220, optional: true },
  { key: "unclaimed", label: "GBP Claimed", minWidth: 115, optional: true },
  { key: "techStack", label: "Tech Stack", minWidth: 160, optional: true },
  { key: "tags", label: "Tags", minWidth: 150, optional: true },
  { key: "socials", label: "Socials", minWidth: 150, optional: true },
  { key: "scrapedAt", label: "Scraped", sortKey: "scraped_at", minWidth: 145, optional: true },
];

const OPTIONAL_COLUMNS = COLUMNS.filter((c) => c.optional);
const PAGE_SIZE_OPTIONS = [25, 50, 100, 250];

function splitValues(value: string | null | undefined): string[] {
  if (!value) return [];
  return value.split(",").map((v) => v.trim()).filter(Boolean);
}

function safeHref(url: string): string {
  return /^https?:\/\//i.test(url) ? url : `https://${url}`;
}

function displayHost(url: string): string {
  try {
    return new URL(safeHref(url)).host.replace(/^www\./, "");
  } catch {
    return url;
  }
}

function CopyTextButton({ text, label = "COPY" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        navigator.clipboard?.writeText(text).catch(() => {});
        setCopied(true);
        setTimeout(() => setCopied(false), 1400);
      }}
      style={{
        border: `1px solid ${color.ink}`,
        background: copied ? color.green : color.sand,
        color: color.ink,
        fontFamily: font.mono,
        fontWeight: 700,
        fontSize: 9.5,
        padding: "2px 6px",
        cursor: "pointer",
        flexShrink: 0,
      }}
    >
      {copied ? "COPIED" : label}
    </button>
  );
}

function ScoreBadge({ value }: { value: number }) {
  const bg = value >= 70 ? color.green : value >= 40 ? color.yellow : color.sand;
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        minWidth: 42,
        height: 24,
        padding: "0 8px",
        border: `2px solid ${color.ink}`,
        background: bg,
        fontFamily: font.mono,
        fontWeight: 700,
        fontSize: 12,
        color: color.ink,
      }}
    >
      {Math.round(value)}
    </span>
  );
}

function StatusPill({ status, suppressed }: { status: LeadStatus; suppressed: boolean }) {
  const bg =
    status === "claimed" ? color.blue : status === "closed" ? color.sand : color.white;
  const fg = color.ink;
  const glyph = status === "claimed" ? "✓" : status === "closed" ? "✕" : "●";
  return (
    <div style={{ display: "flex", gap: 4, flexWrap: "wrap", alignItems: "center" }}>
      <span
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 4,
          height: 20,
          padding: "0 7px",
          border: `2px solid ${color.ink}`,
          background: bg,
          color: fg,
          fontFamily: font.body,
          fontWeight: 700,
          fontSize: 9.5,
          textTransform: "uppercase",
          whiteSpace: "nowrap",
        }}
      >
        {glyph} {status}
      </span>
      {suppressed && (
        <span
          style={{
            display: "inline-flex",
            alignItems: "center",
            height: 20,
            padding: "0 6px",
            border: `2px solid ${color.ink}`,
            background: color.pink,
            color: color.ink,
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 9,
            textTransform: "uppercase",
          }}
        >
          SUPP
        </span>
      )}
    </div>
  );
}

function SentimentBadge({ label, score }: { label: string | null; score?: number | null }) {
  if (!label) return <span style={{ color: color.ink60 }}>—</span>;
  const bg =
    label === "Positive"
      ? color.green
      : label === "Negative"
        ? color.pink
        : label === "Mixed"
          ? color.yellow
          : color.sand;
  const fg = color.ink;
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        padding: "2px 7px",
        border: `2px solid ${color.ink}`,
        background: bg,
        color: fg,
        fontFamily: font.body,
        fontWeight: 700,
        fontSize: 10,
        textTransform: "uppercase",
        whiteSpace: "nowrap",
      }}
    >
      {label}
      {score != null ? ` ${Math.round(score * 100)}%` : ""}
    </span>
  );
}

function socialEntries(lead: LeadRow): { label: string; url: string }[] {
  const map: [keyof LeadRow, string][] = [
    ["facebook", "Facebook"],
    ["instagram", "Instagram"],
    ["linkedin", "LinkedIn"],
    ["twitter", "X / Twitter"],
    ["youtube", "YouTube"],
    ["tiktok", "TikTok"],
    ["whatsapp", "WhatsApp"],
  ];
  return map
    .map(([field, label]) => ({ label, url: String(lead[field] ?? "").trim() }))
    .filter((item) => item.url.length > 0);
}

function ExpandedLeadPanel({
  lead,
  allSets,
  activeSetId,
  onOpenDrawer,
  onAddLeadToSet,
  onRemoveLeadFromSet,
  onQuickStatus,
  onToggleSuppress,
}: {
  lead: LeadRow;
  allSets: LeadSet[];
  activeSetId?: string;
  onOpenDrawer: (lead: LeadRow) => void;
  onAddLeadToSet: (leadId: string, setId: string) => void;
  onRemoveLeadFromSet: (leadId: string, setId: string) => void;
  onQuickStatus: (lead: LeadRow, status: LeadStatus) => void;
  onToggleSuppress: (lead: LeadRow) => void;
}) {
  const phones = splitValues(lead.phone);
  const mobiles = splitValues(lead.mobilePhone);
  const emails = splitValues(lead.email);
  const memberSetIds = new Set(lead.sets.map((s) => s.id));
  const addableSets = allSets.filter((s) => !memberSetIds.has(s.id));
  const addressLine = [
    lead.address,
    [lead.city, lead.state].filter(Boolean).join(", "),
    lead.zipCode,
  ]
    .filter(Boolean)
    .join(", ");

  const labelStyle: React.CSSProperties = {
    margin: 0,
    fontFamily: font.body,
    fontWeight: 700,
    fontSize: 9.5,
    letterSpacing: "0.35px",
    textTransform: "uppercase",
    color: color.ink60,
  };

  return (
    <div
      style={{
        background: color.bg,
        borderTop: `2px solid ${color.ink}`,
        borderBottom: `2px solid ${color.ink}`,
        padding: "12px 16px",
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "12px 24px",
      }}
    >
      {/* 1. Compact Contact Snippet */}
      <div style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 210, maxWidth: 310, flex: "1 1 220px" }}>
        <p style={labelStyle}>Contact</p>
        {mobiles.length === 0 && phones.length === 0 && emails.length === 0 ? (
          <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
            No phone or email extracted.
          </span>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {mobiles.length > 0 && (
              <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                <span style={{ padding: "0 4px", border: `1.5px solid ${color.ink}`, background: color.yellow, fontFamily: font.mono, fontWeight: 700, fontSize: 8.5, flexShrink: 0 }}>
                  MOB
                </span>
                <span style={{ fontFamily: font.mono, fontSize: 11.5, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {mobiles[0]}
                  {mobiles.length > 1 ? ` (+${mobiles.length - 1})` : ""}
                </span>
                <CopyTextButton text={mobiles[0]} />
              </div>
            )}
            {phones.length > 0 && (
              <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                <span style={{ padding: "0 4px", border: `1.5px solid ${color.ink}`, background: color.sand, fontFamily: font.mono, fontWeight: 700, fontSize: 8.5, flexShrink: 0 }}>
                  TEL
                </span>
                <span style={{ fontFamily: font.mono, fontSize: 11.5, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {phones[0]}
                  {phones.length > 1 ? ` (+${phones.length - 1})` : ""}
                </span>
                <CopyTextButton text={phones[0]} />
              </div>
            )}
            {emails.length > 0 && (
              <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                <span style={{ padding: "0 4px", border: `1.5px solid ${color.ink}`, background: color.green, fontFamily: font.mono, fontWeight: 700, fontSize: 8.5, flexShrink: 0 }}>
                  EMAIL
                </span>
                <a
                  href={`mailto:${emails[0]}`}
                  onClick={(e) => e.stopPropagation()}
                  style={{ fontFamily: font.body, fontSize: 11.5, color: textColor.blue, textDecoration: "none", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                >
                  {emails[0]}
                  {emails.length > 1 ? ` (+${emails.length - 1})` : ""}
                </a>
                <CopyTextButton text={emails[0]} />
              </div>
            )}
          </div>
        )}
      </div>

      {/* 2. Compact Web & Location */}
      <div style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 200, maxWidth: 320, flex: "1 1 220px" }}>
        <p style={labelStyle}>Web & Location</p>
        {lead.website ? (
          <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
            <a
              href={safeHref(lead.website)}
              target="_blank"
              rel="noreferrer noopener"
              onClick={(e) => e.stopPropagation()}
              style={{ fontFamily: font.body, fontWeight: 700, fontSize: 12, color: textColor.blue, textDecoration: "none", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
            >
              {displayHost(lead.website)} ↗
            </a>
            <CopyTextButton text={lead.website} />
          </div>
        ) : (
          <span style={{ fontFamily: font.body, fontSize: 11.5, color: color.ink60 }}>
            No website
          </span>
        )}
        <span
          title={addressLine || undefined}
          style={{ fontFamily: font.body, fontSize: 11.5, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
        >
          {addressLine || "No address on file"}
        </span>
        {lead.decisionMaker && (
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            Decision Maker: {lead.decisionMaker}
          </span>
        )}
      </div>

      {/* 3. Quick Status & Sets */}
      <div style={{ display: "flex", flexDirection: "column", gap: 6, minWidth: 200, flex: "1 1 220px" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 5, flexWrap: "wrap" }}>
          <span style={{ ...labelStyle, marginRight: 2 }}>Status:</span>
          {(["open", "claimed", "closed"] as LeadStatus[]).map((st) => (
            <button
              key={st}
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onQuickStatus(lead, st);
              }}
              style={{
                padding: "2px 7px",
                border: `2px solid ${color.ink}`,
                background: lead.status === st ? color.ink : color.white,
                color: lead.status === st ? color.white : color.ink,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 9.5,
                textTransform: "uppercase",
                cursor: "pointer",
              }}
            >
              {st}
            </button>
          ))}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 5, flexWrap: "wrap" }}>
          <span style={{ ...labelStyle, marginRight: 2 }}>Sets:</span>
          {lead.sets.length === 0 && (
            <span style={{ fontFamily: font.body, fontSize: 11, color: color.ink60 }}>Unassigned</span>
          )}
          {lead.sets.map((s) => {
            const cm = setColorMeta(s.color);
            return (
              <span
                key={s.id}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 3,
                  height: 20,
                  padding: "0 5px 0 7px",
                  border: `1.5px solid ${color.ink}`,
                  background: cm.bg,
                  color: cm.fg,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 10,
                }}
              >
                {s.name}
                <button
                  type="button"
                  title={`Remove from ${s.name}`}
                  aria-label={`Remove from ${s.name}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    onRemoveLeadFromSet(lead.id, s.id);
                  }}
                  style={{
                    border: "none",
                    background: "transparent",
                    color: cm.fg,
                    cursor: "pointer",
                    display: "grid",
                    placeItems: "center",
                    padding: 0,
                  }}
                >
                  <CloseIcon sx={{ fontSize: 12 }} />
                </button>
              </span>
            );
          })}
          {addableSets.length > 0 && (
            <select
              value=""
              aria-label="Add lead to set"
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => {
                const sid = e.target.value;
                if (sid) onAddLeadToSet(lead.id, sid);
              }}
              style={{
                height: 22,
                border: `1.5px dashed ${color.ink}`,
                background: color.white,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 10,
                color: color.ink,
                padding: "0 5px",
                cursor: "pointer",
              }}
            >
              <option value="">+ Set…</option>
              {addableSets.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      {/* 4. Actions */}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginLeft: "auto" }}>
        <NeoButton
          variant={lead.suppressed ? "secondary" : "destructive"}
          size="sm"
          onClick={() => onToggleSuppress(lead)}
        >
          {lead.suppressed ? "Unsuppress" : "Suppress"}
        </NeoButton>
        {activeSetId && activeSetId !== "all" && activeSetId !== "unassigned" && (
          <NeoButton
            variant="secondary"
            size="sm"
            onClick={() => onRemoveLeadFromSet(lead.id, activeSetId)}
          >
            Remove
          </NeoButton>
        )}
        <NeoButton
          variant="primary"
          size="sm"
          onClick={() => onOpenDrawer(lead)}
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            Full Detail <OpenInNewIcon sx={{ fontSize: 13 }} />
          </span>
        </NeoButton>
      </div>
    </div>
  );
}

interface Props {
  leads: LeadRow[];
  loading: boolean;
  total: number;
  page: number;
  pageSize: number;
  sortBy: LeadSortBy;
  sortDir: "asc" | "desc";
  selectedIds: Set<string>;
  allSets: LeadSet[];
  activeSetId?: string;
  onToggleSelect: (id: string) => void;
  onToggleSelectAllPage: () => void;
  allFilteredSelected?: boolean;
  selectingAll?: boolean;
  hasActiveFilters?: boolean;
  onSelectAllFiltered?: () => void;
  onClearSelection?: () => void;
  onSortChange: (sortBy: LeadSortBy) => void;
  onPageChange: (page: number) => void;
  onPageSizeChange: (size: number) => void;
  onOpenDrawer: (lead: LeadRow) => void;
  onAddLeadToSet: (leadId: string, setId: string) => void;
  onRemoveLeadFromSet: (leadId: string, setId: string) => void;
  onQuickStatus: (lead: LeadRow, status: LeadStatus) => void;
  onToggleSuppress: (lead: LeadRow) => void;
}

export default function LeadExpandableTable({
  leads,
  loading,
  total,
  page,
  pageSize,
  sortBy,
  sortDir,
  selectedIds,
  allSets,
  activeSetId,
  onToggleSelect,
  onToggleSelectAllPage,
  allFilteredSelected = false,
  selectingAll = false,
  hasActiveFilters = false,
  onSelectAllFiltered,
  onClearSelection,
  onSortChange,
  onPageChange,
  onPageSizeChange,
  onOpenDrawer,
  onAddLeadToSet,
  onRemoveLeadFromSet,
  onQuickStatus,
  onToggleSuppress,
}: Props) {
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const [visibleOptional, setVisibleOptional] = useState<Set<string>>(
    new Set(OPTIONAL_COLUMNS.filter((c) => c.defaultVisible).map((c) => c.key)),
  );
  const [colPickerOpen, setColPickerOpen] = useState(false);

  const toggleExpand = (id: string) =>
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const activeColumns = COLUMNS.filter((c) => !c.optional || visibleOptional.has(c.key));
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const rangeStart = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const rangeEnd = Math.min(total, page * pageSize);
  const allPageSelected = leads.length > 0 && leads.every((r) => selectedIds.has(r.id));
  const allPageExpanded = leads.length > 0 && leads.every((r) => expandedIds.has(r.id));

  const renderCell = (lead: LeadRow, col: ColumnDef): React.ReactNode => {
    switch (col.key) {
      case "name":
        return (
          <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0, flexWrap: "nowrap", overflow: "hidden" }}>
            <span
              title={lead.name || undefined}
              style={{
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 13,
                color: color.ink,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
                minWidth: 0,
              }}
            >
              {lead.name || "—"}
            </span>
            {lead.isUnclaimed && (
              <span
                title="Unclaimed Google Business Profile"
                style={{
                  padding: "0 4px",
                  border: `1.5px solid ${color.ink}`,
                  background: color.yellow,
                  fontFamily: font.mono,
                  fontWeight: 700,
                  fontSize: 8.5,
                  flexShrink: 0,
                }}
              >
                UNC
              </span>
            )}
            {lead.sets.length > 0 && (
              <div style={{ display: "inline-flex", alignItems: "center", gap: 4, flexWrap: "nowrap", flexShrink: 0 }}>
                {lead.sets.slice(0, 2).map((s) => {
                  const cm = setColorMeta(s.color);
                  return (
                    <span
                      key={s.id}
                      title={s.name}
                      style={{
                        padding: "0 5px",
                        border: `1.5px solid ${color.ink}`,
                        background: cm.bg,
                        color: cm.fg,
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 9,
                        lineHeight: "16px",
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        maxWidth: 88,
                        flexShrink: 0,
                      }}
                    >
                      {s.name}
                    </span>
                  );
                })}
                {lead.sets.length > 2 && (
                  <span style={{ fontFamily: font.mono, fontSize: 9.5, color: color.ink60, flexShrink: 0 }}>
                    +{lead.sets.length - 2}
                  </span>
                )}
              </div>
            )}
          </div>
        );
      case "category":
        return <span style={{ fontSize: 12, color: color.ink }}>{lead.category || "—"}</span>;
      case "location":
        return (
          <span style={{ fontSize: 12, color: color.ink }}>
            {[lead.city, lead.state].filter(Boolean).join(", ") || "—"}
          </span>
        );
      case "contact": {
        const hasPhone = Boolean(lead.phone);
        const hasMobile = Boolean(lead.mobilePhone);
        const hasEmail = Boolean(lead.email);
        const hasWeb = Boolean(lead.website);
        if (!hasPhone && !hasMobile && !hasEmail && !hasWeb) {
          return <span style={{ color: color.ink60, fontSize: 12 }}>—</span>;
        }
        return (
          <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
            <div style={{ display: "flex", gap: 4, flexWrap: "nowrap", alignItems: "center" }}>
              {hasEmail && (
                <span title="Has email" style={{ padding: "1px 4px", border: `1.5px solid ${color.ink}`, background: color.green, fontFamily: font.mono, fontWeight: 700, fontSize: 9, flexShrink: 0 }}>
                  EMAIL
                </span>
              )}
              {hasMobile && (
                <span title="Has mobile phone" style={{ padding: "1px 4px", border: `1.5px solid ${color.ink}`, background: color.yellow, fontFamily: font.mono, fontWeight: 700, fontSize: 9, flexShrink: 0 }}>
                  MOB
                </span>
              )}
              {hasPhone && (
                <span title="Has phone" style={{ padding: "1px 4px", border: `1.5px solid ${color.ink}`, background: color.sand, fontFamily: font.mono, fontWeight: 700, fontSize: 9, flexShrink: 0 }}>
                  TEL
                </span>
              )}
              {hasWeb && (
                <a
                  href={safeHref(lead.website!)}
                  target="_blank"
                  rel="noreferrer noopener"
                  title={lead.website!}
                  onClick={(e) => e.stopPropagation()}
                  style={{ padding: "1px 4px", border: `1.5px solid ${color.ink}`, background: color.white, color: textColor.blue, fontFamily: font.mono, fontWeight: 700, fontSize: 9, textDecoration: "none", flexShrink: 0 }}
                >
                  WEB
                </a>
              )}
            </div>
            <span
              title={lead.email ? splitValues(lead.email)[0] : lead.phone ? splitValues(lead.phone)[0] : lead.website!}
              style={{ fontFamily: font.body, fontSize: 11, color: color.ink60, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 210, display: "block" }}
            >
              {lead.email ? splitValues(lead.email)[0] : lead.phone ? splitValues(lead.phone)[0] : displayHost(lead.website!)}
            </span>
          </div>
        );
      }
      case "rating":
        if (lead.rating == null) return <span style={{ color: color.ink60 }}>—</span>;
        return (
          <span style={{ fontFamily: font.mono, fontSize: 12, fontWeight: 700, color: color.ink }}>
            ★ {lead.rating.toFixed(1)}
            {lead.reviewsCount != null && (
              <span style={{ fontWeight: 400, color: color.ink60, fontSize: 11 }}>
                {" "}({lead.reviewsCount})
              </span>
            )}
          </span>
        );
      case "score":
        return <ScoreBadge value={lead.score.value} />;
      case "status":
        return <StatusPill status={lead.status} suppressed={lead.suppressed} />;
      case "job":
        return (
          <span
            title={lead.jobName || lead.jobId}
            style={{
              display: "inline-block",
              maxWidth: 140,
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
              padding: "2px 6px",
              border: `1.5px solid ${color.ink}`,
              background: color.sand,
              fontFamily: font.body,
              fontSize: 10.5,
              color: color.ink,
            }}
          >
            {lead.jobName || `Job #${lead.jobId.slice(0, 6)}`}
          </span>
        );
      case "decisionMaker":
        return <span style={{ fontSize: 12 }}>{lead.decisionMaker || "—"}</span>;
      case "mobilePhone":
        return <span style={{ fontFamily: font.mono, fontSize: 11.5 }}>{lead.mobilePhone ? splitValues(lead.mobilePhone)[0] : "—"}</span>;
      case "address":
        return <span style={{ fontSize: 12 }}>{lead.address || "—"}</span>;
      case "zipCode":
        return <span style={{ fontFamily: font.mono, fontSize: 12 }}>{lead.zipCode || "—"}</span>;
      case "country":
        return <span style={{ fontSize: 12 }}>{lead.country || "—"}</span>;
      case "sentiment":
        return <SentimentBadge label={lead.sentimentLabel} score={lead.sentimentScore} />;
      case "painPoints":
        return <span style={{ fontSize: 11.5, color: color.ink }}>{lead.painPoints || "—"}</span>;
      case "unclaimed":
        return (
          <span style={{ fontSize: 11, fontWeight: 700, color: lead.isUnclaimed ? color.ink : color.ink60 }}>
            {lead.isUnclaimed === true ? "Unclaimed" : lead.isUnclaimed === false ? "Claimed" : "—"}
          </span>
        );
      case "techStack":
        return (
          <span style={{ fontFamily: font.mono, fontSize: 11 }}>
            {lead.techStack.length > 0 ? lead.techStack.join(", ") : "—"}
          </span>
        );
      case "tags":
        return (
          <span style={{ fontFamily: font.mono, fontSize: 11 }}>
            {lead.tags.length > 0 ? lead.tags.map((t) => `#${t}`).join(" ") : "—"}
          </span>
        );
      case "socials": {
        const count = socialEntries(lead).length;
        return (
          <span style={{ fontFamily: font.mono, fontSize: 11.5, color: count > 0 ? color.ink : color.ink60 }}>
            {count > 0 ? `${count} profile${count === 1 ? "" : "s"}` : "—"}
          </span>
        );
      }
      case "scrapedAt":
        return (
          <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
            {new Date(lead.scrapedAt).toLocaleDateString()}
          </span>
        );
      default:
        return null;
    }
  };

  return (
    <div style={{ background: color.white, border: `3px solid ${color.ink}`, boxShadow: shadow.md }}>
      {/* Top table bar */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "10px 14px",
          borderBottom: `2px solid ${color.rule}`,
          gap: 10,
          flexWrap: "wrap",
        }}
      >
        <p style={{ margin: 0, fontFamily: font.body, fontWeight: 600, fontSize: 12, color: color.ink60 }}>
          {loading && leads.length === 0
            ? "Loading leads…"
            : total === 0
              ? "0 matching leads"
              : `Showing ${rangeStart.toLocaleString()}–${rangeEnd.toLocaleString()} of ${total.toLocaleString()} leads`}
          {!loading && expandedIds.size > 0 && ` · ${expandedIds.size} expanded`}
        </p>

        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          {total > 0 && onSelectAllFiltered && (
            <button
              type="button"
              disabled={selectingAll}
              onClick={() => {
                if (allFilteredSelected && onClearSelection) onClearSelection();
                else onSelectAllFiltered();
              }}
              style={{
                height: 30,
                padding: "0 10px",
                border: `2px solid ${color.ink}`,
                background: allFilteredSelected ? color.ink : color.yellow,
                color: allFilteredSelected ? color.white : color.ink,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 10.5,
                textTransform: "uppercase",
                cursor: selectingAll ? "wait" : "pointer",
                whiteSpace: "nowrap",
              }}
            >
              {selectingAll
                ? "Selecting…"
                : allFilteredSelected
                  ? `All ${total.toLocaleString()} Selected · Clear`
                  : hasActiveFilters
                    ? `Select All Filtered (${total.toLocaleString()})`
                    : `Select All (${total.toLocaleString()})`}
            </button>
          )}
          {leads.length > 0 && (
            <button
              type="button"
              onClick={() => {
                if (allPageExpanded) setExpandedIds(new Set());
                else setExpandedIds(new Set(leads.map((l) => l.id)));
              }}
              style={{
                height: 30,
                padding: "0 10px",
                border: `2px solid ${color.ink}`,
                background: color.white,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 10.5,
                textTransform: "uppercase",
                cursor: "pointer",
                color: color.ink,
              }}
            >
              {allPageExpanded ? "Collapse All" : "Expand Page"}
            </button>
          )}
          <div style={{ position: "relative" }}>
            <button
              type="button"
              onClick={() => setColPickerOpen((v) => !v)}
              style={{
                height: 30,
                padding: "0 10px",
                border: `2px solid ${color.ink}`,
                background: color.white,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 10.5,
                textTransform: "uppercase",
                cursor: "pointer",
                color: color.ink,
              }}
            >
              Columns
            </button>
            {colPickerOpen && (
              <>
                <div
                  onClick={() => setColPickerOpen(false)}
                  style={{ position: "fixed", inset: 0, zIndex: 20 }}
                />
                <div
                  style={{
                    position: "absolute",
                    top: "calc(100% + 4px)",
                    right: 0,
                    zIndex: 21,
                    width: 210,
                    maxHeight: 320,
                    overflowY: "auto",
                    background: color.white,
                    border: `3px solid ${color.ink}`,
                    boxShadow: shadow.md,
                    padding: 12,
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                  }}
                >
                  {OPTIONAL_COLUMNS.map((col) => (
                    <div
                      key={col.key}
                      onClick={() =>
                        setVisibleOptional((prev) => {
                          const next = new Set(prev);
                          if (next.has(col.key)) next.delete(col.key);
                          else next.add(col.key);
                          return next;
                        })
                      }
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        fontFamily: font.body,
                        fontSize: 12,
                        color: color.ink,
                        cursor: "pointer",
                      }}
                    >
                      <NeoCheckbox checked={visibleOptional.has(col.key)} />
                      {col.label}
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      {/* Loading */}
      {loading && leads.length === 0 ? (
        <SkeletonTable rows={10} columns={activeColumns.length + 1} />
      ) : (
        <>
          {/* Desktop table */}
          <div className="neo-responsive-table" style={{ overflowX: "auto", maxHeight: 680, overflowY: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", minWidth: 920 }}>
              <thead style={{ position: "sticky", top: 0, zIndex: 4 }}>
                <tr style={{ background: color.sand, borderBottom: `2px solid ${color.ink}` }}>
                  <th
                    scope="col"
                    style={{
                      width: 68,
                      padding: "10px 8px 10px 12px",
                      position: "sticky",
                      left: 0,
                      background: color.sand,
                      zIndex: 5,
                    }}
                  >
                    <NeoCheckbox checked={allPageSelected} onChange={onToggleSelectAllPage} />
                  </th>
                  {activeColumns.map((col) => {
                    const isSorted = col.sortKey === sortBy;
                    return (
                      <th
                        key={col.key}
                        scope="col"
                        aria-sort={isSorted ? (sortDir === "asc" ? "ascending" : "descending") : undefined}
                        onClick={col.sortKey ? () => onSortChange(col.sortKey!) : undefined}
                        style={{
                          textAlign: "left",
                          padding: "10px 12px",
                          minWidth: col.minWidth,
                          fontFamily: font.body,
                          fontWeight: 700,
                          fontSize: "10.5px",
                          letterSpacing: "0.35px",
                          textTransform: "uppercase",
                          color: color.ink,
                          whiteSpace: "nowrap",
                          cursor: col.sortKey ? "pointer" : "default",
                          userSelect: "none",
                          ...(col.key === "name"
                            ? {
                                position: "sticky",
                                left: 68,
                                background: color.sand,
                                borderRight: `2px solid ${color.ink}`,
                                zIndex: 5,
                              }
                            : {}),
                        }}
                      >
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                          {col.label}
                          {isSorted &&
                            (sortDir === "asc" ? (
                              <ArrowUpwardIcon sx={{ fontSize: 13 }} />
                            ) : (
                              <ArrowDownwardIcon sx={{ fontSize: 13 }} />
                            ))}
                        </span>
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {leads.length === 0 && (
                  <tr>
                    <td
                      colSpan={activeColumns.length + 1}
                      style={{
                        padding: "48px 16px",
                        textAlign: "center",
                        fontFamily: font.body,
                        fontSize: 13.5,
                        color: color.ink60,
                      }}
                    >
                      No leads match the current view and filters.
                    </td>
                  </tr>
                )}
                {leads.map((lead, i) => {
                  const isExpanded = expandedIds.has(lead.id);
                  const isSelected = selectedIds.has(lead.id);
                  const isEven = i % 2 === 1;
                  const rowBg = isSelected
                    ? "var(--row-selected)"
                    : isExpanded
                      ? color.bg
                      : isEven
                        ? color.sand
                        : color.white;
                  return (
                    <Fragment key={lead.id}>
                      <tr
                        className="neo-row-enter neo-lead-row"
                        data-selected={isSelected ? "true" : "false"}
                        data-expanded={isExpanded ? "true" : "false"}
                        title="Double-click row to expand"
                        onDoubleClick={(e) => {
                          const target = e.target as HTMLElement | null;
                          if (target?.closest("a, button, input, select, textarea, label")) {
                            return;
                          }
                          window.getSelection?.()?.removeAllRanges();
                          toggleExpand(lead.id);
                        }}
                        style={{
                          borderTop: `1px solid ${color.rule}`,
                          background: rowBg,
                          cursor: "pointer",
                          ["--neo-delay" as string]: `${Math.min(i, 10) * 18}ms`,
                        }}
                      >
                        <td
                          style={{
                            padding: "10px 6px 10px 12px",
                            position: "sticky",
                            left: 0,
                            background: rowBg,
                            zIndex: 2,
                            whiteSpace: "nowrap",
                          }}
                        >
                          <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                            <span onClick={(e) => { e.stopPropagation(); onToggleSelect(lead.id); }}>
                              <NeoCheckbox checked={isSelected} />
                            </span>
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              aria-label={`${isExpanded ? "Collapse" : "Expand"} details for ${lead.name || "lead"}`}
                              title={isExpanded ? "Collapse row" : "Expand row"}
                              onClick={(e) => {
                                e.stopPropagation();
                                toggleExpand(lead.id);
                              }}
                              style={{
                                width: 20,
                                height: 20,
                                display: "grid",
                                placeItems: "center",
                                border: `1.5px solid ${color.rule}`,
                                background: isExpanded ? color.yellow : "transparent",
                                color: color.ink,
                                cursor: "pointer",
                                padding: 0,
                                fontSize: 10,
                                lineHeight: 1,
                              }}
                            >
                              {isExpanded ? "▾" : "▸"}
                            </button>
                          </div>
                        </td>
                        {activeColumns.map((col) => (
                          <td
                            key={col.key}
                            style={{
                              padding: "10px 12px",
                              maxWidth: col.minWidth + 40,
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap",
                              ...(col.key === "name"
                                ? {
                                    position: "sticky",
                                    left: 68,
                                    background: rowBg,
                                    borderRight: `2px solid ${color.ink}`,
                                    zIndex: 2,
                                  }
                                : {}),
                            }}
                          >
                            {renderCell(lead, col)}
                          </td>
                        ))}
                      </tr>
                      {isExpanded && (
                        <tr>
                          <td colSpan={activeColumns.length + 1} style={{ padding: 0 }}>
                            <ExpandedLeadPanel
                              lead={lead}
                              allSets={allSets}
                              activeSetId={activeSetId}
                              onOpenDrawer={onOpenDrawer}
                              onAddLeadToSet={onAddLeadToSet}
                              onRemoveLeadFromSet={onRemoveLeadFromSet}
                              onQuickStatus={onQuickStatus}
                              onToggleSuppress={onToggleSuppress}
                            />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Mobile cards */}
          <div className="neo-responsive-cards" style={{ padding: 12, gap: 10 }}>
            {leads.length === 0 && (
              <p style={{ margin: 0, padding: "24px 0", textAlign: "center", fontFamily: font.body, fontSize: 13, color: color.ink60 }}>
                No leads match the current view and filters.
              </p>
            )}
            {leads.map((lead, i) => {
              const isExpanded = expandedIds.has(lead.id);
              const isSelected = selectedIds.has(lead.id);
              const cardBg = isSelected
                ? "var(--row-selected)"
                : isExpanded
                  ? color.bg
                  : i % 2 === 1
                    ? color.sand
                    : color.white;
              return (
                <div
                  key={lead.id}
                  style={{
                    border: `3px solid ${color.ink}`,
                    background: cardBg,
                  }}
                >
                  <div
                    onClick={() => toggleExpand(lead.id)}
                    style={{
                      padding: 12,
                      display: "flex",
                      flexDirection: "column",
                      gap: 8,
                      cursor: "pointer",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "flex-start" }}>
                      <div style={{ display: "flex", gap: 8, alignItems: "flex-start", minWidth: 0 }}>
                        <div
                          onClick={(e) => {
                            e.stopPropagation();
                            onToggleSelect(lead.id);
                          }}
                          style={{ paddingTop: 2 }}
                        >
                          <NeoCheckbox checked={isSelected} />
                        </div>
                        <div style={{ minWidth: 0 }}>
                          <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 13.5, color: color.ink }}>
                            {lead.name || "—"}
                          </p>
                          <p style={{ margin: "2px 0 0", fontFamily: font.body, fontSize: 11.5, color: color.ink60 }}>
                            {[lead.category, [lead.city, lead.state].filter(Boolean).join(", ")].filter(Boolean).join(" · ") || "—"}
                          </p>
                        </div>
                      </div>
                      <ScoreBadge value={lead.score.value} />
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <StatusPill status={lead.status} suppressed={lead.suppressed} />
                      <span style={{ fontFamily: font.body, fontSize: 10.5, fontWeight: 700, color: color.ink60 }}>
                        {isExpanded ? "Tap to collapse" : "Tap for preview"}
                      </span>
                    </div>
                  </div>
                  {isExpanded && (
                    <ExpandedLeadPanel
                      lead={lead}
                      allSets={allSets}
                      activeSetId={activeSetId}
                      onOpenDrawer={onOpenDrawer}
                      onAddLeadToSet={onAddLeadToSet}
                      onRemoveLeadFromSet={onRemoveLeadFromSet}
                      onQuickStatus={onQuickStatus}
                      onToggleSuppress={onToggleSuppress}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      {/* Pagination Footer */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "10px 14px",
          borderTop: `2px solid ${color.rule}`,
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontFamily: font.body, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}>
            Rows per page
          </span>
          <select
            value={pageSize}
            onChange={(e) => onPageSizeChange(Number(e.target.value))}
            style={{
              border: `2px solid ${color.ink}`,
              background: color.white,
              fontFamily: font.body,
              fontSize: 12,
              color: color.ink,
              padding: "4px 8px",
              cursor: "pointer",
            }}
          >
            {PAGE_SIZE_OPTIONS.map((sz) => (
              <option key={sz} value={sz}>
                {sz}
              </option>
            ))}
          </select>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <NeoButton
            variant="ghost"
            size="sm"
            disabled={page <= 1}
            onClick={() => onPageChange(page - 1)}
          >
            ← Prev
          </NeoButton>
          <span style={{ fontFamily: font.mono, fontSize: 12, color: color.ink }}>
            Page {page} of {pageCount}
          </span>
          <NeoButton
            variant="ghost"
            size="sm"
            disabled={page >= pageCount}
            onClick={() => onPageChange(page + 1)}
          >
            Next →
          </NeoButton>
        </div>
      </div>
    </div>
  );
}
