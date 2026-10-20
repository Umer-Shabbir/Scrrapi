// Shared color mapping, formatting helpers, and modal shell for Lead Sets.

import type React from "react";
import { color, font, shadow, scrim } from "../../theme/neobrutalist";
import type { LeadSetColor, MergeStats } from "../../types";

export const LEAD_SET_COLOR_OPTIONS: { key: LeadSetColor; label: string; bg: string; fg: string }[] = [
  { key: "yellow", label: "Yellow", bg: color.yellow, fg: color.onAccent },
  { key: "blue", label: "Blue", bg: color.blue, fg: color.onAccent },
  { key: "green", label: "Green", bg: color.green, fg: color.onAccent },
  { key: "pink", label: "Pink", bg: color.pink, fg: color.onAccent },
  { key: "purple", label: "Purple", bg: color.purple, fg: color.onAccent },
  { key: "sand", label: "Sand", bg: color.sand, fg: color.ink },
];

export function setColorMeta(key: string | null | undefined) {
  return LEAD_SET_COLOR_OPTIONS.find((opt) => opt.key === key) ?? LEAD_SET_COLOR_OPTIONS[0];
}

export function formatMergeStats(stats: MergeStats, verb = "Added"): string {
  const parts: string[] = [`${verb} ${stats.added.toLocaleString()} lead${stats.added === 1 ? "" : "s"}`];
  if (stats.replacedOlder > 0) {
    parts.push(`${stats.replacedOlder.toLocaleString()} older record${stats.replacedOlder === 1 ? "" : "s"} updated`);
  }
  if (stats.skippedDuplicates > 0) {
    parts.push(`${stats.skippedDuplicates.toLocaleString()} duplicate${stats.skippedDuplicates === 1 ? "" : "s"} skipped`);
  }
  return parts.join(" · ");
}

export function downloadLeadVCard(lead: {
  name: string | null;
  phone: string | null;
  mobilePhone?: string | null;
  email: string | null;
  website: string | null;
  address?: string | null;
  city?: string | null;
  state?: string | null;
  zipCode?: string | null;
}) {
  const addrParts = [lead.address ?? "", lead.city ?? "", lead.state ?? "", lead.zipCode ?? ""];
  const hasAddr = addrParts.some(Boolean);
  const vcard = [
    "BEGIN:VCARD",
    "VERSION:3.0",
    `FN:${lead.name ?? ""}`,
    lead.mobilePhone ? `TEL;TYPE=CELL:${lead.mobilePhone.split(",")[0].trim()}` : "",
    lead.phone ? `TEL;TYPE=WORK:${lead.phone.split(",")[0].trim()}` : "",
    lead.email ? `EMAIL:${lead.email.split(",")[0].trim()}` : "",
    lead.website ? `URL:${lead.website}` : "",
    hasAddr ? `ADR;TYPE=WORK:;;${addrParts.join(";")}` : "",
    "END:VCARD",
  ]
    .filter(Boolean)
    .join("\n");
  const blob = new Blob([vcard], { type: "text/vcard" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${(lead.name ?? "lead").replace(/[^a-z0-9_-]+/gi, "_")}.vcf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export function NeoModal({
  title,
  onClose,
  width = 520,
  children,
}: {
  title: string;
  onClose: () => void;
  width?: number;
  children: React.ReactNode;
}) {
  return (
    <>
      <div
        onClick={onClose}
        className="neo-scrim-enter"
        style={{ position: "fixed", inset: 0, background: scrim, zIndex: 1100 }}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="neo-modal-enter-centered"
        style={{
          position: "fixed",
          top: "50%",
          left: "50%",
          transform: "translate(-50%, -50%)",
          width: `min(${width}px, calc(100vw - 24px))`,
          maxHeight: "calc(100vh - 32px)",
          background: color.white,
          border: `3px solid ${color.ink}`,
          boxShadow: shadow.md,
          zIndex: 1101,
          display: "flex",
          flexDirection: "column",
        }}
      >
        <div
          style={{
            background: color.ink,
            color: color.white,
            padding: "12px 18px",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexShrink: 0,
          }}
        >
          <span
            style={{
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 13,
              letterSpacing: "0.35px",
              textTransform: "uppercase",
            }}
          >
            {title}
          </span>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            style={{
              border: "none",
              background: "transparent",
              color: color.white,
              fontSize: 16,
              cursor: "pointer",
              padding: "0 4px",
              lineHeight: 1,
            }}
          >
            ✕
          </button>
        </div>
        <div style={{ padding: 20, overflowY: "auto", display: "flex", flexDirection: "column", gap: 16 }}>
          {children}
        </div>
      </div>
    </>
  );
}

export const inputStyle: React.CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  padding: "8px 10px",
  border: `2px solid ${color.ink}`,
  background: color.white,
  fontFamily: font.body,
  fontSize: 13,
  color: color.ink,
  outline: "none",
};

export const labelStyle: React.CSSProperties = {
  display: "block",
  marginBottom: 6,
  fontFamily: font.body,
  fontWeight: 700,
  fontSize: 11,
  letterSpacing: "0.35px",
  textTransform: "uppercase",
  color: color.ink,
};
