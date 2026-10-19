// Wide, structured Lead Detail slide-over drawer shared by Lead Sets and Results.
// Opens from the right with a scrim backdrop, Escape-key close, and a prominent
// header close button. Uses a Hero Summary strip, a responsive 2-column card grid
// (1 column on mobile), and a pinned bottom action bar.

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import CloseIcon from "@mui/icons-material/Close";
import OpenInNewIcon from "@mui/icons-material/OpenInNew";
import NeoButton from "./neo/NeoButton";
import { api, ApiError } from "../api/client";
import { color, font, shadow, scrim, mq, textColor } from "../theme/neobrutalist";
import { useMediaQuery } from "../hooks/useMediaQuery";
import type { LeadDetail, LeadSetMembershipRef, LeadStatus } from "../types";
import { downloadLeadVCard, setColorMeta } from "./leadsets/leadSetColors";

interface Props {
  jobId: string;
  leadId: string;
  onClose: () => void;
}

const DRAWER_WIDTH = "min(920px, 85vw)";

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

function socialEntries(lead: LeadDetail): { label: string; url: string }[] {
  const map: [keyof LeadDetail, string][] = [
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

function Card({
  title,
  badge,
  action,
  bg = color.white,
  fullSpan = false,
  children,
}: {
  title: string;
  badge?: React.ReactNode;
  action?: React.ReactNode;
  bg?: string;
  fullSpan?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div
      style={{
        background: bg,
        border: `2.5px solid ${color.ink}`,
        boxShadow: `3px 3px 0px ${color.ink}`,
        padding: 16,
        display: "flex",
        flexDirection: "column",
        gap: 12,
        minWidth: 0,
        gridColumn: fullSpan ? "1 / -1" : undefined,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 8,
          borderBottom: `2px solid ${color.rule}`,
          paddingBottom: 8,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <h3
            style={{
              margin: 0,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11,
              letterSpacing: "0.4px",
              color: color.ink,
              textTransform: "uppercase",
            }}
          >
            {title}
          </h3>
          {badge}
        </div>
        {action}
      </div>
      {children}
    </div>
  );
}

function CopyButton({ value, label = "COPY" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={() => {
        navigator.clipboard?.writeText(value).catch(() => {});
        setCopied(true);
        setTimeout(() => setCopied(false), 1400);
      }}
      style={{
        border: `1.5px solid ${color.ink}`,
        background: copied ? color.green : color.sand,
        color: copied ? color.onAccent : color.ink,
        cursor: "pointer",
        minHeight: 24,
        padding: "2px 7px",
        fontFamily: font.mono,
        fontWeight: 700,
        fontSize: 11,
        flexShrink: 0,
      }}
    >
      {copied ? "COPIED" : label}
    </button>
  );
}

function ScoreDial({ value }: { value: number }) {
  const pct = Math.max(0, Math.min(100, value));
  const ringColor = pct >= 70 ? color.green : pct >= 40 ? color.yellow : color.pink;
  return (
    <div
      style={{
        width: 76,
        height: 76,
        borderRadius: "50%",
        border: `3px solid ${color.ink}`,
        display: "grid",
        placeItems: "center",
        background: `conic-gradient(${ringColor} ${pct * 3.6}deg, ${color.sand} 0deg)`,
        flexShrink: 0,
      }}
    >
      <div
        style={{
          width: 56,
          height: 56,
          borderRadius: "50%",
          background: color.white,
          border: `2px solid ${color.ink}`,
          display: "grid",
          placeItems: "center",
        }}
      >
        <span style={{ fontFamily: font.head, fontSize: 21, color: color.ink, lineHeight: 1 }}>
          {Math.round(pct)}
        </span>
      </div>
    </div>
  );
}

function FieldRow({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, paddingBottom: 6, borderBottom: `1px solid ${color.rule}` }}>
      <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase", flexShrink: 0 }}>
        {label}
      </span>
      <span style={{ fontFamily: font.body, fontSize: 12.5, color: color.ink, textAlign: "right", wordBreak: "break-word" }}>
        {value}
      </span>
    </div>
  );
}

function ContactRow({
  tag,
  tagBg,
  tagFg,
  value,
  meta,
  href,
}: {
  tag: string;
  tagBg: string;
  tagFg?: string;
  value: string;
  meta: string;
  href?: string;
}) {
  const resolvedFg = tagFg ?? (tagBg === color.sand || tagBg === color.white ? color.ink : color.onAccent);
  return (
    <div
      style={{
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        gap: 10,
        padding: "8px 10px",
        border: `1.5px solid ${color.rule}`,
        background: color.bg,
      }}
    >
      <div style={{ display: "flex", alignItems: "flex-start", gap: 8, minWidth: 0 }}>
        <span
          style={{
            padding: "2px 6px",
            border: `1.5px solid ${color.ink}`,
            background: tagBg,
            color: resolvedFg,
            fontFamily: font.mono,
            fontWeight: 700,
            fontSize: 11,
            flexShrink: 0,
            marginTop: 2,
          }}
        >
          {tag}
        </span>
        <div style={{ minWidth: 0 }}>
          {href ? (
            <a
              href={href}
              style={{
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 13,
                color: textColor.blue,
                textDecoration: "none",
                display: "block",
                wordBreak: "break-all",
              }}
            >
              {value}
            </a>
          ) : (
            <p style={{ margin: 0, fontFamily: font.mono, fontWeight: 600, fontSize: 12.5, color: color.ink, wordBreak: "break-all" }}>
              {value}
            </p>
          )}
          <p style={{ margin: "2px 0 0", fontFamily: font.body, fontSize: 11, color: color.ink60 }}>
            {meta}
          </p>
        </div>
      </div>
      <CopyButton value={value} />
    </div>
  );
}

function HeroSummary({
  lead,
  updating,
  onStatusChange,
}: {
  lead: LeadDetail;
  updating: boolean;
  onStatusChange: (status: LeadStatus) => void;
}) {
  return (
    <div
      style={{
        background: color.white,
        border: `3px solid ${color.ink}`,
        boxShadow: `4px 4px 0px ${color.ink}`,
        padding: 18,
        display: "flex",
        flexDirection: "column",
        gap: 14,
      }}
    >
      <div style={{ display: "flex", gap: 16, alignItems: "flex-start", flexWrap: "wrap" }}>
        <ScoreDial value={lead.score.value} />

        <div style={{ flex: 1, minWidth: 220, display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 22, color: color.ink, lineHeight: 1.15 }}>
              {lead.name || "Unnamed Lead"}
            </h2>
            {lead.rating != null && (
              <span
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 4,
                  padding: "2px 8px",
                  border: `2px solid ${color.ink}`,
                  background: color.sand,
                  fontFamily: font.mono,
                  fontWeight: 700,
                  fontSize: 11.5,
                  color: color.ink,
                }}
              >
                ★ {lead.rating.toFixed(1)}
                {lead.reviewsCount != null ? ` (${lead.reviewsCount})` : ""}
              </span>
            )}
          </div>

          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            <span
              style={{
                padding: "2px 8px",
                border: `2px solid ${color.ink}`,
                background: color.sand,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11,
                textTransform: "uppercase",
                color: color.ink,
              }}
            >
              {lead.category || "Uncategorized"}
            </span>
            {lead.decisionMaker && (
              <span
                style={{
                  padding: "2px 8px",
                  border: `2px solid ${color.ink}`,
                  background: color.yellow,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  color: color.onAccent,
                }}
              >
                👤 {lead.decisionMaker}
              </span>
            )}
            {lead.isUnclaimed && (
              <span
                style={{
                  padding: "2px 8px",
                  border: `2px solid ${color.ink}`,
                  background: color.orange,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  textTransform: "uppercase",
                  color: color.onAccent,
                }}
              >
                Unclaimed GBP
              </span>
            )}
            {lead.suppressed && (
              <span
                style={{
                  padding: "2px 8px",
                  border: `2px solid ${color.ink}`,
                  background: color.pink,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  textTransform: "uppercase",
                  color: color.onAccent,
                }}
              >
                Suppressed
              </span>
            )}
          </div>

          {/* Score reasons */}
          {lead.score.reasons.length > 0 ? (
            <div style={{ display: "flex", gap: 5, flexWrap: "wrap" }}>
              {lead.score.reasons.map((reason) => (
                <span
                  key={reason}
                  style={{
                    padding: "2px 6px",
                    border: `1.5px solid ${color.rule}`,
                    background: color.bg,
                    fontFamily: font.body,
                    fontSize: 11,
                    color: color.ink60,
                  }}
                >
                  + {reason}
                </span>
              ))}
            </div>
          ) : (
            <p style={{ margin: 0, fontFamily: font.body, fontSize: 11.5, color: color.ink60 }}>
              No score signals recorded yet.
            </p>
          )}
        </div>

        {/* Status quick switcher */}
        <div style={{ display: "flex", flexDirection: "column", gap: 5, alignItems: "flex-start" }}>
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase", letterSpacing: "0.35px" }}>
            Status
          </span>
          <div style={{ display: "flex", gap: 4 }}>
            {(["open", "claimed", "closed"] as LeadStatus[]).map((st) => {
              const active = lead.status === st;
              const activeBg = st === "claimed" ? color.blue : st === "closed" ? color.ink : color.yellow;
              const activeFg = st === "closed" ? color.white : color.onAccent;
              return (
                <button
                  key={st}
                  type="button"
                  disabled={updating}
                  onClick={() => onStatusChange(st)}
                  style={{
                    padding: "4px 9px",
                    border: `2px solid ${color.ink}`,
                    background: active ? activeBg : color.white,
                    color: active ? activeFg : color.ink,
                    boxShadow: active ? `2px 2px 0px ${color.ink}` : "none",
                    fontFamily: font.body,
                    fontWeight: 700,
                    fontSize: 11,
                    textTransform: "uppercase",
                    cursor: updating ? "wait" : "pointer",
                  }}
                >
                  {st}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}

function ContactCard({ lead }: { lead: LeadDetail }) {
  const phones = splitValues(lead.phone);
  const mobiles = splitValues(lead.mobilePhone);
  const emails = splitValues(lead.email);
  const totalCount = phones.length + mobiles.length + emails.length;

  return (
    <Card
      title="Contact & Channels"
      badge={
        totalCount > 0 ? (
          <span style={{ fontFamily: font.mono, fontWeight: 700, fontSize: 11, color: color.ink60 }}>
            ({totalCount})
          </span>
        ) : null
      }
    >
      {totalCount === 0 ? (
        <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
          No phone numbers or email addresses extracted yet.
        </p>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {mobiles.map((mobile) => (
            <ContactRow
              key={`mobile-${mobile}`}
              tag="MOB"
              tagBg={color.yellow}
              value={mobile}
              meta="Direct Mobile / Personal Line"
              href={`tel:${mobile}`}
            />
          ))}
          {phones.map((phone) => (
            <ContactRow
              key={`phone-${phone}`}
              tag="TEL"
              tagBg={color.sand}
              value={phone}
              meta={lead.phoneSource ? `Found via ${lead.phoneSource}` : "Main / Store Line"}
              href={`tel:${phone}`}
            />
          ))}
          {emails.map((email) => (
            <ContactRow
              key={`email-${email}`}
              tag="EMAIL"
              tagBg={color.green}
              value={email}
              meta={lead.emailSource ? `Found via ${lead.emailSource}` : "Source unknown"}
              href={`mailto:${email}`}
            />
          ))}
        </div>
      )}
    </Card>
  );
}

function WebSocialsCard({ lead }: { lead: LeadDetail }) {
  const socials = socialEntries(lead);
  return (
    <Card title="Web, Tech & Socials">
      {lead.website ? (
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 8,
            padding: "8px 10px",
            border: `1.5px solid ${color.rule}`,
            background: color.bg,
          }}
        >
          <a
            href={safeHref(lead.website)}
            target="_blank"
            rel="noreferrer noopener"
            style={{
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 13,
              color: textColor.blue,
              textDecoration: "none",
              display: "inline-flex",
              alignItems: "center",
              gap: 5,
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {displayHost(lead.website)} <OpenInNewIcon sx={{ fontSize: 13 }} />
          </a>
          <CopyButton value={lead.website} />
        </div>
      ) : (
        <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
          No website found.
        </p>
      )}

      {lead.techStack.length > 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}>
            Tech Stack
          </span>
          <div style={{ display: "flex", gap: 5, flexWrap: "wrap" }}>
            {lead.techStack.map((tech) => (
              <span
                key={tech}
                style={{
                  border: `1.5px solid ${color.ink}`,
                  background: color.sand,
                  padding: "2px 7px",
                  fontFamily: font.mono,
                  fontWeight: 600,
                  fontSize: 11,
                  color: color.ink,
                }}
              >
                {tech}
              </span>
            ))}
          </div>
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}>
          Social Profiles ({socials.length})
        </span>
        {socials.length === 0 && !lead.otherSocials ? (
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
            No social profiles extracted.
          </p>
        ) : (
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {socials.map((s) => (
              <a
                key={s.label}
                href={safeHref(s.url)}
                target="_blank"
                rel="noreferrer noopener"
                style={{
                  padding: "4px 9px",
                  border: `2px solid ${color.ink}`,
                  background: color.white,
                  color: textColor.blue,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  textDecoration: "none",
                }}
              >
                {s.label} ↗
              </a>
            ))}
          </div>
        )}
        {lead.otherSocials && (
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 11.5, color: color.ink60, wordBreak: "break-word" }}>
            Other: {lead.otherSocials}
          </p>
        )}
        {lead.socialEnrichmentJson && Object.keys(lead.socialEnrichmentJson).length > 0 && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
            <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}>
              Enriched Social Details
            </span>
            {Object.entries(lead.socialEnrichmentJson).map(([plat, info]) => {
              if (!info || typeof info !== "object") return null;
              const stats: string[] = [];
              if (info.followers != null) stats.push(`${String(info.followers)} followers`);
              if (info.likes != null) stats.push(`${String(info.likes)} likes`);
              if (info.postsCount != null) stats.push(`${String(info.postsCount)} posts`);
              if (info.employees) stats.push(String(info.employees));
              if (info.industry) stats.push(String(info.industry));
              if (info.category) stats.push(String(info.category));
              const desc = info.headline || info.bio || info.about;
              return (
                <div
                  key={plat}
                  style={{
                    border: `2px solid ${color.ink}`,
                    background: color.sand,
                    padding: "6px 8px",
                    display: "flex",
                    flexDirection: "column",
                    gap: 3,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                    <strong style={{ fontFamily: font.body, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
                      {plat}
                    </strong>
                    {Boolean(info.scrapedAt) && (
                      <span style={{ fontFamily: font.mono, fontSize: 10, color: color.ink60 }}>
                        {new Date(String(info.scrapedAt)).toLocaleDateString()}
                      </span>
                    )}
                  </div>
                  {stats.length > 0 && (
                    <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink }}>
                      {stats.join(" · ")}
                    </span>
                  )}
                  {Boolean(desc) && (
                    <span style={{ fontFamily: font.body, fontSize: 11.5, color: color.ink60, wordBreak: "break-word" }}>
                      {String(desc).slice(0, 220)}
                    </span>
                  )}
                  {Boolean(info.latestPostDate) && (
                    <span style={{ fontFamily: font.mono, fontSize: 10.5, color: color.ink60 }}>
                      Latest post: {String(info.latestPostDate)}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </Card>
  );
}

function LocationCard({ lead }: { lead: LeadDetail }) {
  const hasCoords = lead.latitude != null && lead.longitude != null;
  const fullAddress = [
    lead.address,
    [lead.city, lead.state].filter(Boolean).join(", "),
    lead.zipCode,
    lead.country,
  ]
    .filter(Boolean)
    .join(", ");
  const mapsUrl = hasCoords
    ? `https://www.google.com/maps?q=${lead.latitude},${lead.longitude}`
    : fullAddress
      ? `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(fullAddress)}`
      : null;

  return (
    <Card
      title="Location & Coordinates"
      action={
        mapsUrl ? (
          <a
            href={mapsUrl}
            target="_blank"
            rel="noreferrer noopener"
            style={{
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11,
              color: textColor.blue,
              textDecoration: "none",
              display: "inline-flex",
              alignItems: "center",
              gap: 3,
            }}
          >
            Open Maps <OpenInNewIcon sx={{ fontSize: 12 }} />
          </a>
        ) : null
      }
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <FieldRow label="Street" value={lead.address || "—"} />
        <FieldRow label="City / State" value={[lead.city, lead.state].filter(Boolean).join(", ") || "—"} />
        <FieldRow label="ZIP / Country" value={[lead.zipCode, lead.country].filter(Boolean).join(" · ") || "—"} />
        {hasCoords && (
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, paddingTop: 2 }}>
            <span style={{ fontFamily: font.mono, fontSize: 11.5, color: color.ink60 }}>
              {lead.latitude!.toFixed(4)}° N, {Math.abs(lead.longitude!).toFixed(4)}° {lead.longitude! < 0 ? "W" : "E"}
            </span>
            <CopyButton value={`${lead.latitude}, ${lead.longitude}`} label="COPY COORDS" />
          </div>
        )}
      </div>
    </Card>
  );
}

function ReviewsSentimentCard({ lead }: { lead: LeadDetail }) {
  const painPointsList = splitValues(lead.painPoints);
  const sentimentBg =
    lead.sentimentLabel === "Positive"
      ? color.green
      : lead.sentimentLabel === "Negative"
        ? color.pink
        : lead.sentimentLabel === "Mixed"
          ? color.yellow
          : color.sand;
  const sentimentFg = lead.sentimentLabel === "Negative" ? color.white : color.ink;

  if (lead.rating == null && lead.reviewsCount == null && !lead.sentimentLabel && painPointsList.length === 0) {
    return (
      <Card title="Reviews & Sentiment">
        <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
          No rating, sentiment, or pain-point signals recorded yet.
        </p>
      </Card>
    );
  }

  return (
    <Card title="Reviews & Sentiment">
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        {lead.rating != null && (
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 4,
              padding: "4px 10px",
              border: `2px solid ${color.ink}`,
              background: color.sand,
              fontFamily: font.mono,
              fontWeight: 700,
              fontSize: 13,
              color: color.ink,
            }}
          >
            ★ {lead.rating.toFixed(1)}
            {lead.reviewsCount != null && (
              <span style={{ fontWeight: 400, color: color.ink60, fontSize: 11.5 }}>
                ({lead.reviewsCount} reviews)
              </span>
            )}
          </span>
        )}
        {lead.sentimentLabel && (
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              padding: "4px 10px",
              border: `2px solid ${color.ink}`,
              background: sentimentBg,
              color: sentimentFg,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11,
              textTransform: "uppercase",
            }}
          >
            {lead.sentimentLabel}
            {lead.sentimentScore != null ? ` (${Math.round(lead.sentimentScore * 100)}%)` : ""}
          </span>
        )}
      </div>

      {painPointsList.length > 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: textColor.pink, textTransform: "uppercase" }}>
            Extracted Customer Pain Points ({painPointsList.length})
          </span>
          {painPointsList.map((point) => (
            <div
              key={point}
              style={{
                padding: "6px 10px",
                border: `1.5px solid ${color.rule}`,
                borderLeft: `4px solid ${color.pink}`,
                background: color.bg,
                fontFamily: font.body,
                fontSize: 12,
                color: color.ink,
              }}
            >
              {point}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function AiIcebreakerCard({ lead }: { lead: LeadDetail }) {
  if (!lead.aiIcebreaker) return null;
  return (
    <Card
      title="AI Icebreaker"
      bg="var(--tint-purple)"
      fullSpan
      action={<CopyButton value={lead.aiIcebreaker} />}
    >
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 13.5, lineHeight: 1.55, color: color.ink }}>
        {lead.aiIcebreaker}
      </p>
    </Card>
  );
}

function LeadSetsAndTagsCard({
  lead,
  onEditTags,
}: {
  lead: LeadDetail;
  onEditTags: () => void;
}) {
  const queryClient = useQueryClient();
  const membershipQuery = useQuery({
    queryKey: ["lead-sets-for-lead", lead.id],
    queryFn: () =>
      api.get<{
        memberSetIds: string[];
        sets: LeadSetMembershipRef[];
        allSets: LeadSetMembershipRef[];
      }>(`/api/lead-sets/by-lead/${lead.id}`),
  });

  const addMutation = useMutation({
    mutationFn: (setId: string) =>
      api.post(`/api/lead-sets/${setId}/members`, { resultIds: [lead.id] }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["lead-sets-for-lead", lead.id] });
      queryClient.invalidateQueries({ queryKey: ["lead-sets"] });
      queryClient.invalidateQueries({ queryKey: ["lead-set-leads"] });
    },
  });

  const removeMutation = useMutation({
    mutationFn: (setId: string) =>
      api.post(`/api/lead-sets/${setId}/members/remove`, { resultIds: [lead.id] }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["lead-sets-for-lead", lead.id] });
      queryClient.invalidateQueries({ queryKey: ["lead-sets"] });
      queryClient.invalidateQueries({ queryKey: ["lead-set-leads"] });
    },
  });

  const data = membershipQuery.data;
  const memberSetIds = new Set(data?.memberSetIds ?? []);
  const addable = data?.allSets.filter((s) => !memberSetIds.has(s.id)) ?? [];

  return (
    <Card title="Lead Sets & Tags" fullSpan>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 16 }}>
        {/* Lead Sets */}
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}>
            Lead Set Memberships
          </span>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
            {!data ? (
              <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>Loading…</span>
            ) : (
              <>
                {data.sets.length === 0 && (
                  <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
                    Not in any Set yet.
                  </span>
                )}
                {data.sets.map((s) => {
                  const cm = setColorMeta(s.color);
                  return (
                    <span
                      key={s.id}
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 5,
                        height: 24,
                        padding: "0 6px 0 9px",
                        border: `2px solid ${color.ink}`,
                        background: cm.bg,
                        color: cm.fg,
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 11,
                      }}
                    >
                      {s.name}
                      <button
                        type="button"
                        aria-label={`Remove from ${s.name}`}
                        onClick={() => removeMutation.mutate(s.id)}
                        style={{
                          border: "none",
                          background: "transparent",
                          color: cm.fg,
                          cursor: "pointer",
                          padding: 0,
                          display: "grid",
                          placeItems: "center",
                        }}
                      >
                        <CloseIcon sx={{ fontSize: 13 }} />
                      </button>
                    </span>
                  );
                })}
                {addable.length > 0 && (
                  <select
                    value=""
                    aria-label="Add lead to set"
                    onChange={(e) => {
                      if (e.target.value) addMutation.mutate(e.target.value);
                    }}
                    style={{
                      height: 26,
                      border: `2px dashed ${color.ink}`,
                      background: color.white,
                      fontFamily: font.body,
                      fontWeight: 700,
                      fontSize: 11,
                      color: color.ink,
                      padding: "0 8px",
                      cursor: "pointer",
                    }}
                  >
                    <option value="">+ Add to Set…</option>
                    {addable.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                )}
              </>
            )}
          </div>
        </div>

        {/* Tags */}
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}>
              Tags ({lead.tags.length})
            </span>
            <button
              type="button"
              onClick={onEditTags}
              style={{
                border: `1.5px solid ${color.ink}`,
                background: color.sand,
                color: color.ink,
                cursor: "pointer",
                padding: "2px 7px",
                fontFamily: font.mono,
                fontWeight: 700,
                fontSize: 11,
              }}
            >
              EDIT TAGS
            </button>
          </div>
          {lead.tags.length === 0 ? (
            <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
              No tags assigned.
            </span>
          ) : (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {lead.tags.map((tag) => (
                <span
                  key={tag}
                  style={{
                    padding: "2px 8px",
                    border: `2px solid ${color.ink}`,
                    background: color.sand,
                    fontFamily: font.mono,
                    fontWeight: 700,
                    fontSize: 11,
                    color: color.ink,
                  }}
                >
                  #{tag}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

function ProvenanceCard({ lead }: { lead: LeadDetail }) {
  return (
    <Card title="Provenance">
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <FieldRow label="Job ID" value={<span style={{ fontFamily: font.mono, fontSize: 12 }}>#{lead.jobId.slice(0, 8)}</span>} />
        <FieldRow label="Scraped At" value={new Date(lead.scrapedAt).toLocaleString()} />
        <FieldRow label="Phone Source" value={lead.phoneSource || "—"} />
        <FieldRow label="Email Source" value={lead.emailSource || "—"} />
        <FieldRow
          label="GBP Listing"
          value={lead.isUnclaimed === true ? "Unclaimed" : lead.isUnclaimed === false ? "Claimed" : "Unknown"}
        />
      </div>
    </Card>
  );
}

function HistoryCard({ lead }: { lead: LeadDetail }) {
  return (
    <Card
      title="Change History"
      badge={
        lead.history.length > 0 ? (
          <span style={{ fontFamily: font.mono, fontWeight: 700, fontSize: 11, color: color.ink60 }}>
            ({lead.history.length})
          </span>
        ) : null
      }
    >
      {lead.history.length === 0 ? (
        <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
          No changes recorded — this is the first time this business was scraped.
        </p>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 220, overflowY: "auto" }}>
          {lead.history.map((entry, i) => (
            <div
              key={`${entry.changedAt}-${entry.field}-${i}`}
              style={{
                display: "flex",
                flexDirection: "column",
                gap: 3,
                padding: "7px 10px",
                border: `1.5px solid ${color.rule}`,
                background: color.bg,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span
                  style={{
                    padding: "1px 6px",
                    border: `1.5px solid ${color.ink}`,
                    background: color.sand,
                    fontFamily: font.mono,
                    fontWeight: 700,
                    fontSize: 11,
                    textTransform: "uppercase",
                    color: color.ink,
                  }}
                >
                  {entry.field}
                </span>
                <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                  {new Date(entry.changedAt).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}
                </span>
              </div>
              <p style={{ margin: 0, fontFamily: font.body, fontSize: 12, color: color.ink, wordBreak: "break-word" }}>
                <span style={{ color: color.ink60 }}>{entry.oldValue ?? "—"}</span>
                {" → "}
                <strong>{entry.newValue ?? "—"}</strong>
              </p>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function DrawerShell({
  title,
  onClose,
  footer,
  children,
}: {
  title: string;
  onClose: () => void;
  footer?: React.ReactNode;
  children: React.ReactNode;
}) {
  const isMobile = useMediaQuery(mq.mobile);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return (
    <>
      <div
        className="neo-scrim-enter"
        onClick={onClose}
        style={{ position: "fixed", inset: 0, background: scrim, zIndex: 1000 }}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="neo-slide-enter"
        style={{
          position: "fixed",
          top: 0,
          right: 0,
          bottom: 0,
          width: isMobile ? "100%" : DRAWER_WIDTH,
          maxWidth: "100vw",
          background: color.bg,
          borderLeft: isMobile ? "none" : `3px solid ${color.ink}`,
          boxShadow: isMobile ? "none" : shadow.lg,
          zIndex: 1001,
          display: "flex",
          flexDirection: "column",
          ["--neo-slide-from" as string]: "translateX(36px)",
        }}
      >
        {/* Sticky Top Header */}
        <div
          style={{
            borderBottom: `3px solid ${color.ink}`,
            background: color.ink,
            color: color.white,
            padding: "14px 20px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 12,
            flexShrink: 0,
          }}
        >
          <span
            style={{
              fontFamily: font.head,
              fontSize: 15,
              letterSpacing: "0.3px",
              textTransform: "uppercase",
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {title}
          </span>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close lead details"
            title="Close (Esc)"
            style={{
              width: 34,
              height: 34,
              border: `2px solid ${color.white}`,
              background: "transparent",
              color: color.white,
              cursor: "pointer",
              display: "grid",
              placeItems: "center",
              flexShrink: 0,
              padding: 0,
            }}
          >
            <CloseIcon sx={{ fontSize: 19 }} />
          </button>
        </div>

        {/* Scrollable Body */}
        <div
          style={{
            flex: 1,
            overflowY: "auto",
            padding: isMobile ? 14 : 20,
            display: "flex",
            flexDirection: "column",
            gap: 16,
          }}
        >
          {children}
        </div>

        {/* Pinned Bottom Action Bar */}
        {footer && (
          <div
            style={{
              borderTop: `3px solid ${color.ink}`,
              background: color.white,
              padding: isMobile ? "12px 14px" : "12px 20px",
              flexShrink: 0,
            }}
          >
            {footer}
          </div>
        )}
      </div>
    </>
  );
}

function SkeletonBlock({ height }: { height: number }) {
  return <div className="neo-skeleton" style={{ width: "100%", height, border: `2px solid ${color.rule}` }} />;
}

export default function LeadDetailDrawer({ jobId, leadId, onClose }: Props) {
  const queryClient = useQueryClient();
  const isMobile = useMediaQuery(mq.mobile);

  const leadQuery = useQuery({
    queryKey: ["lead", jobId, leadId],
    queryFn: () => api.get<LeadDetail>(`/api/jobs/${jobId}/results/${leadId}`),
  });

  const updateLead = useMutation({
    mutationFn: (body: { status?: LeadStatus; tags?: string[]; suppressed?: boolean }) =>
      api.patch<LeadDetail>(`/api/jobs/${jobId}/results/${leadId}`, body),
    onSuccess: (lead) => {
      queryClient.setQueryData(["lead", jobId, leadId], lead);
      queryClient.invalidateQueries({ queryKey: ["lead-set-leads"] });
      queryClient.invalidateQueries({ queryKey: ["lead-sets"] });
    },
  });

  const lead = leadQuery.data;
  const title = lead?.name ?? "Lead Details";

  if (leadQuery.isLoading) {
    return (
      <DrawerShell title={title} onClose={onClose}>
        <SkeletonBlock height={128} />
        <div style={{ display: "grid", gridTemplateColumns: isMobile ? "1fr" : "repeat(2, minmax(0, 1fr))", gap: 16 }}>
          <SkeletonBlock height={170} />
          <SkeletonBlock height={170} />
          <SkeletonBlock height={150} />
          <SkeletonBlock height={150} />
        </div>
        <SkeletonBlock height={110} />
      </DrawerShell>
    );
  }

  if (leadQuery.isError || !lead) {
    return (
      <DrawerShell title={title} onClose={onClose}>
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 12,
            padding: "56px 16px",
            background: color.white,
            border: `3px solid ${color.ink}`,
            boxShadow: `4px 4px 0px ${color.ink}`,
          }}
        >
          <div style={{ width: 32, height: 32, background: color.pink, border: `3px solid ${color.ink}`, transform: "rotate(6deg)" }} />
          <p style={{ margin: 0, fontFamily: font.head, fontSize: 16, color: color.ink, textAlign: "center" }}>
            LEAD DETAILS FAILED TO LOAD
          </p>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60, textAlign: "center" }}>
            {leadQuery.error instanceof ApiError
              ? leadQuery.error.message
              : "This lead's full record could not be fetched."}
          </p>
          <p style={{ margin: 0, fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
            ERR_LEAD_FETCH_FAILED
          </p>
          <NeoButton variant="destructive" onClick={() => leadQuery.refetch()}>
            Retry
          </NeoButton>
        </div>
      </DrawerShell>
    );
  }

  const handleEditTags = () => {
    const next = window.prompt("Tags (comma-separated)", lead.tags.join(", "));
    if (next === null) return;
    updateLead.mutate({ tags: next.split(",").map((t) => t.trim()).filter(Boolean) });
  };

  return (
    <DrawerShell
      title={title}
      onClose={onClose}
      footer={
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", justifyContent: "space-between", alignItems: "center" }}>
          <NeoButton
            variant={lead.suppressed ? "secondary" : "destructive"}
            size="sm"
            loading={updateLead.isPending}
            onClick={() => updateLead.mutate({ suppressed: !lead.suppressed })}
          >
            {lead.suppressed ? "Unsuppress" : "Suppress"}
          </NeoButton>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <NeoButton variant="secondary" size="sm" onClick={() => downloadLeadVCard(lead)}>
              Copy vCard
            </NeoButton>
            <NeoButton variant="secondary" size="sm" onClick={handleEditTags}>
              Tag
            </NeoButton>
            <NeoButton
              variant="primary"
              size="sm"
              onClick={async () => {
                const crm = window.prompt("Push to which CRM? (hubspot, gohighlevel, pipedrive)", "hubspot");
                if (!crm) return;
                try {
                  const res: any = await api.post(`/api/integrations/${crm}/sync`, { lead });
                  window.alert(`Push successful:\n${JSON.stringify(res.syncResult || res)}`);
                } catch (err: any) {
                  window.alert(`Push failed:\n${err.message || err.toString()}`);
                }
              }}
            >
              Push to CRM
            </NeoButton>
          </div>
        </div>
      }
    >
      {updateLead.isError && (
        <div
          style={{
            padding: "8px 12px",
            border: `2px solid ${color.ink}`,
            background: color.pink,
            color: color.onAccent,
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 12,
          }}
        >
          {updateLead.error instanceof ApiError ? updateLead.error.message : "Failed to update lead."}
        </div>
      )}

      {/* Hero Summary */}
      <HeroSummary
        lead={lead}
        updating={updateLead.isPending}
        onStatusChange={(status) => updateLead.mutate({ status })}
      />

      {/* Structured 2-column Card Grid */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: isMobile ? "1fr" : "repeat(2, minmax(0, 1fr))",
          gap: 16,
          alignItems: "start",
        }}
      >
        <ContactCard lead={lead} />
        <WebSocialsCard lead={lead} />
        <LocationCard lead={lead} />
        <ReviewsSentimentCard lead={lead} />
        <AiIcebreakerCard lead={lead} />
        <LeadSetsAndTagsCard lead={lead} onEditTags={handleEditTags} />
        <ProvenanceCard lead={lead} />
        <HistoryCard lead={lead} />
      </div>
    </DrawerShell>
  );
}
