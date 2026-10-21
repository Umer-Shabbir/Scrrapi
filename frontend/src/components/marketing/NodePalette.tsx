// Left node palette for the Automation workflow canvas.

import { useState } from "react";
import type { AutomationNodeType } from "../../types";
import { color, font } from "../../theme/neobrutalist";
import { NODE_META } from "./AutomationNodes";

interface PaletteItem {
  type: AutomationNodeType;
  label: string;
  desc: string;
  group: string;
}

const PALETTE: PaletteItem[] = [
  // Triggers
  { type: "schedule_trigger", label: "Schedule / Cron Trigger", desc: "Timed batch re-check", group: "TRIGGERS" },
  // Email & Outreach
  { type: "send_gmail", label: "Send Gmail", desc: "OAuth / App PW pool", group: "OUTREACH" },
  { type: "send_smtp", label: "Send SMTP / Email", desc: "Pro mailbox pool", group: "OUTREACH" },
  { type: "send_whatsapp", label: "Send WhatsApp", desc: "Meta Cloud / Twilio", group: "OUTREACH" },
  { type: "social_dm", label: "Social DM / Task", desc: "LI / IG / FB + task queue", group: "OUTREACH" },
  // Timing & Logic
  { type: "delay", label: "Delay / Wait", desc: "Wait mins / hrs / days", group: "LOGIC" },
  { type: "condition", label: "Condition (If/Else)", desc: "Reply, field, tag, score", group: "LOGIC" },
  { type: "ab_split", label: "A/B Split Test", desc: "Split % to A / B copy", group: "LOGIC" },
  { type: "lead_score_op", label: "Lead Score / Math", desc: "Add, sub, recalc score", group: "LOGIC" },
  // Free-first Enrichment
  { type: "clean_data", label: "Clean Lead Data", desc: "Name, city, web, phone, email", group: "ENRICH" },
  { type: "find_website", label: "Find Website", desc: "Verify or search URL", group: "ENRICH" },
  { type: "deep_crawl", label: "Deep Site Crawl", desc: "Emails, mobiles, owner", group: "ENRICH" },
  { type: "facebook_scraper", label: "Facebook Scraper", desc: "Logged-in FB page info", group: "ENRICH" },
  { type: "instagram_scraper", label: "Instagram Scraper", desc: "Logged-in IG profile info", group: "ENRICH" },
  { type: "linkedin_scraper", label: "LinkedIn Scraper", desc: "Logged-in LI profile/co", group: "ENRICH" },
  { type: "check_generic_email", label: "Check Generic Email", desc: "info@ vs personal", group: "ENRICH" },
  { type: "registry_lookup", label: "Registry Lookup", desc: "10 free official registries", group: "ENRICH" },
  { type: "xray_lookup", label: "X-Ray LinkedIn", desc: "Search API owner lookup", group: "ENRICH" },
  { type: "pattern_verify", label: "Pattern + Verify", desc: "Infer & bulk verify", group: "ENRICH" },
  { type: "waterfall_enrich", label: "Waterfall APIs", desc: "Hunter / Prospeo / etc.", group: "ENRICH" },
  { type: "verify_email_mx", label: "Verify Email MX", desc: "Check domain MX record", group: "ENRICH" },
  { type: "tech_fingerprint", label: "Tech Stack", desc: "CMS, pixels, chat, hosting", group: "ENRICH" },
  { type: "site_audit", label: "Website Audit", desc: "SSL, speed, pixels, form", group: "ENRICH" },
  // AI
  { type: "ai_icebreaker", label: "AI Icebreaker", desc: "Claude email opener", group: "AI" },
  { type: "ai_qualifier", label: "AI Qualifier", desc: "LLM fit / no-fit branch", group: "AI" },
  // Lead & CRM
  { type: "move_to_lead_set", label: "Move to Lead Set", desc: "Auto-trigger outreach", group: "LEAD / CRM" },
  { type: "push_crm", label: "Push to CRM", desc: "HubSpot / GHL / Pipedrive", group: "LEAD / CRM" },
  { type: "sheets_append", label: "Sheets / Airtable", desc: "Append / upsert row", group: "LEAD / CRM" },
  { type: "webhook", label: "HTTP / Webhook", desc: "Slack, Zapier, lookup", group: "LEAD / CRM" },
  { type: "update_lead", label: "Update Lead", desc: "Status, tags, suppress", group: "LEAD / CRM" },
  { type: "stop", label: "Stop / End", desc: "Complete sequence", group: "LEAD / CRM" },
];

const GROUPS = ["TRIGGERS", "OUTREACH", "ENRICH", "AI", "LOGIC", "LEAD / CRM"];

export default function NodePalette({
  selectedType,
  onPreviewNode,
  onAddNode,
}: {
  selectedType?: AutomationNodeType | null;
  onPreviewNode: (type: AutomationNodeType) => void;
  onAddNode: (type: AutomationNodeType) => void;
}) {
  const [filter, setFilter] = useState("");
  const q = filter.trim().toLowerCase();

  return (
    <div
      style={{
        width: 232,
        flexShrink: 0,
        borderRight: `3px solid ${color.ink}`,
        background: color.bg,
        padding: 12,
        overflowY: "auto",
        display: "flex",
        flexDirection: "column",
        gap: 12,
      }}
    >
      <div>
        <div style={{ fontFamily: font.head, fontSize: 13, color: color.ink }}>NODES ({PALETTE.length})</div>
        <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60, marginTop: 2 }}>
          Click to inspect · Double-click to add
        </div>
        <input
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Search nodes..."
          style={{
            marginTop: 6,
            width: "100%",
            boxSizing: "border-box",
            border: `2px solid ${color.ink}`,
            background: color.white,
            padding: "5px 8px",
            fontFamily: font.body,
            fontSize: 11.5,
          }}
        />
      </div>

      {GROUPS.map((grp) => {
        const items = PALETTE.filter(
          (p) =>
            p.group === grp &&
            (!q || p.label.toLowerCase().includes(q) || p.desc.toLowerCase().includes(q)),
        );
        if (!items.length) return null;
        return (
          <div key={grp} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, letterSpacing: "0.4px", color: color.ink60 }}>
              {grp}
            </div>
            {items.map((item) => {
              const meta = NODE_META[item.type];
              const Icon = meta.Icon;
              const isSelected = selectedType === item.type;
              return (
                <div
                  key={item.type}
                  draggable
                  title="Click to view details · Double-click or drag to add"
                  onDragStart={(e) => {
                    e.dataTransfer.setData("application/marketing-node", item.type);
                    e.dataTransfer.effectAllowed = "move";
                  }}
                  onClick={() => onPreviewNode(item.type)}
                  onDoubleClick={() => onAddNode(item.type)}
                  style={{
                    border: `2.5px solid ${color.ink}`,
                    background: isSelected ? color.yellow : color.white,
                    color: isSelected ? color.onAccent : color.ink,
                    boxShadow: `3px 3px 0px ${color.ink}`,
                    padding: "7px 8px",
                    cursor: "pointer",
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                    userSelect: "none",
                  }}
                >
                  <div
                    style={{
                      width: 26,
                      height: 26,
                      flexShrink: 0,
                      border: `2px solid ${color.ink}`,
                      background: meta.headerBg,
                      color: meta.headerText,
                      display: "grid",
                      placeItems: "center",
                    }}
                  >
                    <Icon sx={{ fontSize: 15 }} />
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11.5, color: color.ink }}>
                      {item.label}
                    </div>
                    <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                      {item.desc}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}
