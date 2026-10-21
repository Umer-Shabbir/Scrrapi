// Custom neobrutalist @xyflow/react node components for the Automation Canvas.

import { Handle, Position, type NodeProps } from "@xyflow/react";
import AccountBalanceIcon from "@mui/icons-material/AccountBalance";
import AlternateEmailIcon from "@mui/icons-material/AlternateEmail";
import AutoAwesomeIcon from "@mui/icons-material/AutoAwesome";
import CalculateIcon from "@mui/icons-material/Calculate";
import CallSplitIcon from "@mui/icons-material/CallSplit";
import ChatIcon from "@mui/icons-material/Chat";
import CleaningServicesIcon from "@mui/icons-material/CleaningServices";
import CloudSyncIcon from "@mui/icons-material/CloudSync";
import EditNoteIcon from "@mui/icons-material/EditNote";
import EventRepeatIcon from "@mui/icons-material/EventRepeat";
import FacebookIcon from "@mui/icons-material/Facebook";
import FilterAltIcon from "@mui/icons-material/FilterAlt";
import FlagIcon from "@mui/icons-material/Flag";
import ForumIcon from "@mui/icons-material/Forum";
import InstagramIcon from "@mui/icons-material/Instagram";
import LanguageIcon from "@mui/icons-material/Language";
import LayersIcon from "@mui/icons-material/Layers";
import LinkedInIcon from "@mui/icons-material/LinkedIn";
import MailIcon from "@mui/icons-material/Mail";
import ManageSearchIcon from "@mui/icons-material/ManageSearch";
import MemoryIcon from "@mui/icons-material/Memory";
import PlayCircleIcon from "@mui/icons-material/PlayCircle";
import PsychologyIcon from "@mui/icons-material/Psychology";
import ScheduleIcon from "@mui/icons-material/Schedule";
import ScienceIcon from "@mui/icons-material/Science";
import SecurityIcon from "@mui/icons-material/Security";
import TableChartIcon from "@mui/icons-material/TableChart";
import TravelExploreIcon from "@mui/icons-material/TravelExplore";
import VerifiedUserIcon from "@mui/icons-material/VerifiedUser";
import WaterfallChartIcon from "@mui/icons-material/WaterfallChart";
import WebhookIcon from "@mui/icons-material/Webhook";
import type { AutomationNodeData, AutomationNodeType, BatchDelayUnit, NodeRuntimeTelemetry } from "../../types";
import { color, font, shadow, textColor } from "../../theme/neobrutalist";
import { describeConditionRule } from "./conditionCatalog";

export interface NodeVisualMeta {
  title: string;
  headerBg: string;
  headerText: string;
  Icon: typeof PlayCircleIcon;
  branches?: [{ id: string; label: string; bg: string }, { id: string; label: string; bg: string }];
}

export const NODE_META: Record<AutomationNodeType, NodeVisualMeta> = {
  start: { title: "START", headerBg: color.green, headerText: color.onAccent, Icon: PlayCircleIcon },
  schedule_trigger: {
    title: "SCHEDULE TRIGGER",
    headerBg: "#86efac",
    headerText: color.onAccent,
    Icon: EventRepeatIcon,
  },
  send_gmail: { title: "SEND GMAIL", headerBg: color.yellow, headerText: color.onAccent, Icon: MailIcon },
  send_smtp: { title: "SEND SMTP", headerBg: color.blue, headerText: color.onAccent, Icon: AlternateEmailIcon },
  send_whatsapp: { title: "SEND WHATSAPP", headerBg: "#4ade80", headerText: color.onAccent, Icon: ChatIcon },
  social_dm: { title: "SOCIAL DM / TASK", headerBg: "#c4b5fd", headerText: color.onAccent, Icon: ForumIcon },
  delay: { title: "DELAY / WAIT", headerBg: color.orange, headerText: color.onAccent, Icon: ScheduleIcon },
  condition: {
    title: "CONDITION",
    headerBg: color.purple,
    headerText: color.onAccent,
    Icon: CallSplitIcon,
    branches: [
      { id: "true", label: "TRUE", bg: color.green },
      { id: "false", label: "FALSE", bg: color.pink },
    ],
  },
  ab_split: {
    title: "A/B SPLIT",
    headerBg: color.yellow,
    headerText: color.onAccent,
    Icon: ScienceIcon,
    branches: [
      { id: "a", label: "VAR A", bg: color.blue },
      { id: "b", label: "VAR B", bg: color.orange },
    ],
  },
  webhook: { title: "HTTP / WEBHOOK", headerBg: color.ink, headerText: color.white, Icon: WebhookIcon },
  update_lead: { title: "UPDATE LEAD", headerBg: color.sand, headerText: color.ink, Icon: EditNoteIcon },
  lead_score_op: { title: "LEAD SCORE OP", headerBg: "#fde047", headerText: color.onAccent, Icon: CalculateIcon },
  stop: { title: "STOP / END", headerBg: color.pink, headerText: color.onAccent, Icon: FlagIcon },
  // Enrichment
  find_website: { title: "FIND WEBSITE", headerBg: "#a5f3fc", headerText: color.onAccent, Icon: LanguageIcon },
  deep_crawl: { title: "DEEP SITE CRAWL", headerBg: "#7dd3fc", headerText: color.onAccent, Icon: TravelExploreIcon },
  registry_lookup: { title: "REGISTRY LOOKUP", headerBg: "#bbf7d0", headerText: color.onAccent, Icon: AccountBalanceIcon },
  xray_lookup: { title: "X-RAY LINKEDIN", headerBg: "#fde68a", headerText: color.onAccent, Icon: ManageSearchIcon },
  pattern_verify: { title: "PATTERN + VERIFY", headerBg: "#86efac", headerText: color.onAccent, Icon: VerifiedUserIcon },
  waterfall_enrich: { title: "WATERFALL API", headerBg: "#fed7aa", headerText: color.onAccent, Icon: WaterfallChartIcon },
  check_generic_email: {
    title: "CHECK GENERIC",
    headerBg: "#e9d5ff",
    headerText: color.onAccent,
    Icon: FilterAltIcon,
    branches: [
      { id: "generic", label: "GENERIC", bg: color.orange },
      { id: "personal", label: "PERSONAL", bg: color.green },
    ],
  },
  verify_email_mx: {
    title: "VERIFY EMAIL MX",
    headerBg: "#c7d2fe",
    headerText: color.onAccent,
    Icon: SecurityIcon,
    branches: [
      { id: "valid", label: "VALID", bg: color.green },
      { id: "invalid", label: "INVALID", bg: color.pink },
    ],
  },
  tech_fingerprint: { title: "TECH STACK", headerBg: "#e5e7eb", headerText: color.onAccent, Icon: MemoryIcon },
  site_audit: { title: "SITE AUDIT", headerBg: "#fecaca", headerText: color.onAccent, Icon: SecurityIcon },
  clean_data: { title: "CLEAN DATA", headerBg: "#d9f99d", headerText: color.onAccent, Icon: CleaningServicesIcon },
  // AI
  ai_icebreaker: { title: "AI ICEBREAKER", headerBg: color.purple, headerText: color.onAccent, Icon: AutoAwesomeIcon },
  ai_qualifier: {
    title: "AI QUALIFIER",
    headerBg: color.purple,
    headerText: color.onAccent,
    Icon: PsychologyIcon,
    branches: [
      { id: "qualified", label: "FIT", bg: color.green },
      { id: "disqualified", label: "NO FIT", bg: color.pink },
    ],
  },
  // CRM / Segmentation
  move_to_lead_set: { title: "MOVE TO SET", headerBg: color.yellow, headerText: color.onAccent, Icon: LayersIcon },
  push_crm: { title: "PUSH TO CRM", headerBg: color.blue, headerText: color.onAccent, Icon: CloudSyncIcon },
  sheets_append: { title: "SHEETS / AIRTABLE", headerBg: "#6ee7b7", headerText: color.onAccent, Icon: TableChartIcon },
  // Authenticated Social Scrapers (top-tier leads)
  facebook_scraper: { title: "FACEBOOK SCRAPER", headerBg: "#bfdbfe", headerText: color.onAccent, Icon: FacebookIcon },
  instagram_scraper: { title: "INSTAGRAM SCRAPER", headerBg: "#fbcfe8", headerText: color.onAccent, Icon: InstagramIcon },
  linkedin_scraper: { title: "LINKEDIN SCRAPER", headerBg: "#93c5fd", headerText: color.onAccent, Icon: LinkedInIcon },
};

export interface RenderNodeData extends AutomationNodeData {
  _count?: number;
  _hasError?: boolean;
  _accountLabel?: string;
  _leadSetLabel?: string;
  _targetSetLabel?: string;
  _runtime?: NodeRuntimeTelemetry;
}

export const DEFAULT_BATCH_BY_TYPE: Record<
  Exclude<AutomationNodeType, "start" | "schedule_trigger">,
  { batchSize: number; batchDelayAmount: number; batchDelayUnit: BatchDelayUnit }
> = {
  stop: { batchSize: 50, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  send_gmail: { batchSize: 5, batchDelayAmount: 60, batchDelayUnit: "seconds" },
  send_smtp: { batchSize: 5, batchDelayAmount: 60, batchDelayUnit: "seconds" },
  send_whatsapp: { batchSize: 5, batchDelayAmount: 30, batchDelayUnit: "seconds" },
  social_dm: { batchSize: 5, batchDelayAmount: 20, batchDelayUnit: "seconds" },
  sheets_append: { batchSize: 10, batchDelayAmount: 5, batchDelayUnit: "seconds" },
  lead_score_op: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  deep_crawl: { batchSize: 3, batchDelayAmount: 15, batchDelayUnit: "seconds" },
  facebook_scraper: { batchSize: 1, batchDelayAmount: 90, batchDelayUnit: "seconds" },
  instagram_scraper: { batchSize: 1, batchDelayAmount: 90, batchDelayUnit: "seconds" },
  linkedin_scraper: { batchSize: 1, batchDelayAmount: 90, batchDelayUnit: "seconds" },
  find_website: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  registry_lookup: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  xray_lookup: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  pattern_verify: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  waterfall_enrich: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  site_audit: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  tech_fingerprint: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  ai_icebreaker: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  ai_qualifier: { batchSize: 5, batchDelayAmount: 10, batchDelayUnit: "seconds" },
  webhook: { batchSize: 10, batchDelayAmount: 5, batchDelayUnit: "seconds" },
  push_crm: { batchSize: 10, batchDelayAmount: 5, batchDelayUnit: "seconds" },
  clean_data: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  update_lead: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  move_to_lead_set: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  check_generic_email: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  verify_email_mx: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  condition: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  ab_split: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  delay: { batchSize: 25, batchDelayAmount: 0, batchDelayUnit: "seconds" },
};

function formatBatchBadge(
  nodeType: Exclude<AutomationNodeType, "start" | "schedule_trigger">,
  data: RenderNodeData,
): string {
  const def = DEFAULT_BATCH_BY_TYPE[nodeType];
  const size = Math.max(1, Math.round(Number(data.batchSize ?? def.batchSize)));
  const amt = Number(data.batchDelayAmount ?? def.batchDelayAmount);
  const unit = String(data.batchDelayUnit ?? def.batchDelayUnit).toLowerCase();
  if (amt > 0) {
    const shortUnit = unit === "minutes" ? "m" : unit === "hours" ? "h" : unit === "days" ? "d" : "s";
    return `B:${size} · ${amt}${shortUnit}`;
  }
  return `B:${size}`;
}

function summarize(type: AutomationNodeType, data: RenderNodeData): string {
  if (type === "start") return data._leadSetLabel || "Assign a Lead Set";
  if (type === "schedule_trigger") {
    const cron = String(data.cronExpression || "0 9 * * 1").trim();
    const flt = String(data.filterRule || "all");
    const limitRaw = Number(data.batchLimit ?? 500);
    const limit = Number.isFinite(limitRaw) && limitRaw > 0 ? Math.min(10000, Math.round(limitRaw)) : 500;
    const fltLabel = flt === "all" ? "all leads" : flt;
    return `${cron} · ${fltLabel}\nmax ${limit}/run`;
  }
  if (type === "send_whatsapp") {
    const prov = String(data.provider || "auto").toUpperCase();
    const mode =
      data.messageMode === "template"
        ? `Tpl: ${String(data.templateName || data.contentSid || "—").trim() || "—"}`
        : String(data.bodyText || "").trim().slice(0, 28) || "No message";
    return `${prov} · ${mode}`;
  }
  if (type === "social_dm") {
    const plat = String(data.platform || "auto").toUpperCase();
    const mode =
      data.dmMode === "task"
        ? "Task queue"
        : data.dmMode === "api"
          ? "API send"
          : "API + task fallback";
    return `${plat} · ${mode}`;
  }
  if (type === "sheets_append") {
    const prov = data.provider === "airtable" ? "Airtable" : "Google Sheets";
    const target =
      data.provider === "airtable"
        ? String(data.airtableTableName || "table")
        : String(data.sheetTab || "Sheet1");
    return `${prov} → ${target}`;
  }
  if (type === "lead_score_op") {
    const op = String(data.operation || "add");
    const rawPts = Number(data.points ?? 10);
    const pts = Number.isFinite(rawPts) ? Math.round(rawPts) : 0;
    if (op === "recalculate") return "Recalculate base + delta";
    if (op === "reset_delta") return "Reset adjustments to 0";
    if (op === "set_delta") return `Set delta = ${pts >= 0 ? "+" : ""}${pts}`;
    return `${op === "subtract" ? "-" : "+"}${Math.abs(pts)} pts${data.reason ? ` · ${String(data.reason).slice(0, 18)}` : ""}`;
  }
  if (type === "send_gmail" || type === "send_smtp") {
    const poolCount = Array.isArray(data.accountIds)
      ? data.accountIds.length
      : data.accountId
        ? 1
        : 0;
    const acc =
      poolCount > 1
        ? `Pool: ${poolCount} accounts (rotating)`
        : poolCount === 1
          ? data._accountLabel || "Selected account"
          : "No account";
    const subj = data.subject ? `"${String(data.subject).slice(0, 34)}"` : "No subject yet";
    return `${acc}\n${subj}`;
  }
  if (type === "delay") {
    const jMin = Number(data.jitterMinMinutes ?? 0);
    const jMax = Number(data.jitterMaxMinutes ?? 0);
    const jitter = jMax > 0 && jMax >= jMin ? ` (+${jMin}–${jMax}m)` : "";
    return `Wait ${data.amount ?? 1} ${data.unit ?? "days"}${jitter}${data.waitForSendWindow ? " · window" : ""}`;
  }
  if (type === "ab_split") {
    const rawPct = Number(data.variantAPercent ?? 50);
    const pctA = Number.isFinite(rawPct) ? Math.max(1, Math.min(99, Math.round(rawPct))) : 50;
    return `Split ${pctA}% A / ${100 - pctA}% B`;
  }
  if (type === "webhook") {
    const method = String(data.method || "POST").toUpperCase();
    const rawUrl = String(data.url || "").trim();
    const shortUrl = rawUrl ? rawUrl.replace(/^https?:\/\//i, "").slice(0, 26) : "No URL";
    const mapCount =
      data.saveResponseFields && typeof data.saveResponseFields === "object"
        ? Object.keys(data.saveResponseFields).length
        : 0;
    return `${method} ${shortUrl}${mapCount ? ` · map ${mapCount}` : ""}`;
  }
  if (type === "find_website") {
    const mode = data.overwrite ? "Search & overwrite" : "Verify or search";
    const api = data.useSearchApiFallback === false ? "" : " + API";
    return `${mode}${api}`;
  }
  if (type === "deep_crawl") {
    const pages = Math.max(1, Math.min(50, Math.round(Number(data.maxPages ?? 10) || 10)));
    return `${data.overwrite ? "Overwrite" : "Merge"} · up to ${pages} pages`;
  }
  if (type === "facebook_scraper" || type === "instagram_scraper" || type === "linkedin_scraper") {
    const ids = Array.isArray(data.socialAccountIds)
      ? data.socialAccountIds
      : data.accountId
        ? [data.accountId]
        : [];
    const poolText =
      ids.length > 1
        ? `Pool: ${ids.length} accounts`
        : ids.length === 1
          ? data._accountLabel || "1 account selected"
          : "No account selected";
    const skipDays = Number(data.skipIfScrapedWithinDays ?? 30);
    return `${poolText}\n${skipDays > 0 ? `Skip <${skipDays}d` : "Always scrape"}`;
  }
  if (type === "registry_lookup") {
    const mode = String(data.registry || "auto");
    const LABELS: Record<string, string> = {
      auto: "Auto (10 registries)",
      nppes: "US NPPES",
      companies_house: "UK Companies House",
      france_rne: "France RNE / Sirene",
      norway_brreg: "Norway Brreg",
      denmark_cvr: "Denmark CVR",
      propublica_nonprofit: "US Nonprofits (IRS)",
      nz_nzbn: "NZ NZBN v5",
      au_abn: "Australia ABN",
      gleif: "GLEIF Global LEI",
      opencorporates: "OpenCorporates",
    };
    const label = LABELS[mode] || mode;
    return data.overwrite ? `${label} · overwrite` : label;
  }
  if (type === "xray_lookup") {
    const prov = String(data.provider || "auto");
    const label =
      prov === "serper"
        ? "Serper.dev"
        : prov === "brave"
          ? "Brave Search"
          : prov === "serpapi"
            ? "SerpAPI"
            : "Auto (Serper/Brave/SerpAPI)";
    return data.overwrite ? `${label} · overwrite` : label;
  }
  if (type === "pattern_verify") {
    const prov = String(data.provider || "auto");
    const label =
      prov === "millionverifier"
        ? "MillionVerifier"
        : prov === "zerobounce"
          ? "ZeroBounce"
          : prov === "neverbounce"
            ? "NeverBounce"
            : prov === "mx_only"
              ? "MX-only"
              : "Auto";
    const max = Math.max(1, Math.min(7, Math.round(Number(data.maxCandidates ?? 5) || 5)));
    return `${label} · max ${max}${data.acceptCatchAll ? " · catch-all" : ""}`;
  }
  if (type === "waterfall_enrich") {
    const provs = Array.isArray(data.providers) ? data.providers : null;
    if (provs && provs.length === 0) return "No providers selected";
    const provLabel = provs && provs.length < 4 ? provs.join(", ") : "all 4 APIs";
    return data.onlyIfMissingOrGeneric === false
      ? `Always run (${provLabel})`
      : `Missing/generic (${provLabel})`;
  }
  if (type === "check_generic_email") {
    if (data.checkMode === "primary_only") return "Primary email only";
    return data.promotePersonalEmail === false ? "Scan all emails" : "Scan all · promote direct";
  }
  if (type === "verify_email_mx") {
    const mode = data.mxCheckMode === "primary_only" ? "Primary only" : "Scan all";
    return data.rejectDisposable === false ? `${mode} · MX` : `${mode} · MX + disposable`;
  }
  if (type === "tech_fingerprint") {
    return data.overwrite ? "CMS, pixels, chat · overwrite" : "CMS, pixels, chat & hosting";
  }
  if (type === "site_audit") {
    const ms = Math.max(500, Math.min(15000, Math.round(Number(data.slowThresholdMs ?? 2500) || 2500)));
    return `SSL, <${(ms / 1000).toFixed(1)}s, mobile, form`;
  }
  if (type === "clean_data") {
    const enabled: string[] = [];
    if (data.stripLegalSuffixes !== false) enabled.push("name");
    if (data.titleCaseCity !== false) enabled.push("city");
    if (data.normalizeWebsite !== false) enabled.push("web");
    if (data.normalizePhones !== false) enabled.push("phone");
    if (data.normalizeEmails !== false) enabled.push("email");
    return enabled.length ? `Clean: ${enabled.join(" · ")}` : "No rules enabled";
  }
  if (type === "ai_icebreaker") {
    const model = String(data.model || "");
    const mLabel = model.includes("sonnet") ? "Sonnet" : "Haiku";
    const tone = String(data.tone || "conversational");
    return `${mLabel} · ${tone}${data.overwrite ? " · overwrite" : ""}`;
  }
  if (type === "ai_qualifier") {
    const model = String(data.model || "").includes("sonnet") ? "Sonnet" : "Haiku";
    const crit = String(data.criteria || "").trim();
    return crit ? `${model} · ${crit.slice(0, 32)}` : `${model} · Add criteria…`;
  }
  if (type === "move_to_lead_set") {
    return `${data.removeFromSource ? "Move" : "Copy"} → ${data._targetSetLabel || "select set"}`;
  }
  if (type === "push_crm") {
    const raw = String(data.provider || "hubspot").toLowerCase();
    const label =
      raw === "gohighlevel" || raw === "ghl"
        ? "GoHighLevel"
        : raw === "pipedrive"
          ? "Pipedrive"
          : raw === "hubspot"
            ? "HubSpot"
            : raw;
    const syncFlag = data.skipIfAlreadySynced === false ? "re-sync" : "skip synced";
    return `Sync to ${label} · ${syncFlag}`;
  }
  if (type === "condition") {
    return describeConditionRule(data.ruleType, data.field, data.value);
  }
  if (type === "update_lead") {
    const parts: string[] = [];
    if (data.setStatus) parts.push(`status→${data.setStatus}`);
    const addTags = Array.isArray(data.addTags)
      ? data.addTags.map((t) => String(t).trim()).filter(Boolean)
      : [];
    const removeTags = Array.isArray(data.removeTags)
      ? data.removeTags.map((t) => String(t).trim()).filter(Boolean)
      : [];
    if (addTags.length) parts.push(`+${addTags.join(",")}`);
    if (removeTags.length) parts.push(`-${removeTags.join(",")}`);
    if (data.setSuppressed !== undefined && data.setSuppressed !== null) {
      parts.push(data.setSuppressed ? "suppress" : "unsuppress");
    }
    return parts.join(" · ") || "No lead changes";
  }
  return String(data.label || "End of sequence");
}

function NodeShell({
  nodeType,
  data,
  selected,
}: {
  nodeType: AutomationNodeType;
  data: RenderNodeData;
  selected?: boolean;
}) {
  const meta = NODE_META[nodeType];
  const Icon = meta.Icon;
  const hasError = Boolean(data._hasError);
  const count = data._count ?? 0;

  return (
    <div
      style={{
        width: 230,
        border: `3px solid ${hasError ? color.pink : color.ink}`,
        background: color.white,
        boxShadow: selected ? `6px 6px 0px ${color.blue}` : shadow.sm,
        fontFamily: font.body,
        position: "relative",
      }}
    >
      {nodeType !== "start" && nodeType !== "schedule_trigger" && (
        <Handle
          type="target"
          position={Position.Top}
          style={{ width: 12, height: 12, background: color.white, border: `3px solid ${color.ink}`, top: -7 }}
        />
      )}

      <div
        style={{
          background: meta.headerBg,
          color: meta.headerText,
          borderBottom: `3px solid ${color.ink}`,
          padding: "6px 10px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 6,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 11, letterSpacing: "0.35px" }}>
          <Icon sx={{ fontSize: 15 }} />
          {meta.title}
        </div>
        {count > 0 && (
          <span style={{ background: color.ink, color: color.white, padding: "1px 6px", fontSize: 11, fontFamily: font.mono, fontWeight: 700 }}>
            {count}
          </span>
        )}
      </div>

      <div style={{ padding: "10px 12px", display: "flex", flexDirection: "column", gap: 4 }}>
        <div style={{ fontWeight: 700, fontSize: 13, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {data.label || meta.title}
        </div>
        <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60, whiteSpace: "pre-line", lineHeight: 1.35, wordBreak: "break-word" }}>
          {summarize(nodeType, data)}
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 2 }}>
          {nodeType === "start" || nodeType === "schedule_trigger" ? (
            <>
              {(data._runtime?.inboxCount ?? 0) > 0 && (
                <span
                  title="Leads waiting in the Start pool to be pulled by the next node"
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.sand,
                    color: color.ink,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  POOL {data._runtime!.inboxCount}
                </span>
              )}
              {data._runtime?.status === "paused" && (
                <span
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.pink,
                    color: color.onAccent,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  PAUSED
                </span>
              )}
            </>
          ) : nodeType === "stop" ? (
            <>
              <span
                title="Terminal sink — leads reaching this node are marked completed"
                style={{
                  border: `1.5px solid ${color.ink}`,
                  background: color.sand,
                  color: color.ink,
                  padding: "1px 5px",
                  fontFamily: font.mono,
                  fontSize: 11,
                  fontWeight: 700,
                }}
              >
                END
              </span>
              {data._runtime?.status === "paused" && (
                <span
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.pink,
                    color: color.onAccent,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  PAUSED
                </span>
              )}
            </>
          ) : (
            <>
              <span
                title="Batch size and post-batch delay"
                style={{
                  border: `1.5px solid ${color.ink}`,
                  background: color.sand,
                  color: color.ink,
                  padding: "1px 5px",
                  fontFamily: font.mono,
                  fontSize: 11,
                  fontWeight: 700,
                }}
              >
                {formatBatchBadge(nodeType, data)}
              </span>
              {data._runtime?.status === "paused" && (
                <span
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.pink,
                    color: color.onAccent,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  PAUSED
                </span>
              )}
              {data._runtime?.status === "blocked" && (
                <span
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.pink,
                    color: color.onAccent,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  HOLD
                </span>
              )}
              {data._runtime?.status === "cooldown" && (
                <span
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.orange,
                    color: color.onAccent,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  COOL {data._runtime.cooldownRemainingS}s
                </span>
              )}
              {data._runtime?.status === "processing" && (
                <span
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.blue,
                    color: color.onAccent,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  RUN {data._runtime.inBatchCount}
                </span>
              )}
              {(data._runtime?.outboxCount ?? 0) > 0 && (
                <span
                  title="Processed batches held aside FIFO waiting for child node"
                  style={{
                    border: `1.5px solid ${color.ink}`,
                    background: color.yellow,
                    color: color.onAccent,
                    padding: "1px 5px",
                    fontFamily: font.mono,
                    fontSize: 11,
                    fontWeight: 700,
                  }}
                >
                  OUT {data._runtime!.outboxCount}
                  {data._runtime!.outboxBatches > 1 ? ` (${data._runtime!.outboxBatches}b)` : ""}
                </span>
              )}
            </>
          )}
        </div>
        {hasError && <div style={{ fontSize: 11, fontWeight: 700, color: textColor.pink }}>⚠ NEEDS CONFIG</div>}
      </div>

      {meta.branches ? (
        <>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "4px 14px 8px", fontFamily: font.mono, fontSize: 11, fontWeight: 700 }}>
            <span style={{ color: color.ink }}>{meta.branches[0].label}</span>
            <span style={{ color: color.ink }}>{meta.branches[1].label}</span>
          </div>
          <Handle
            id={meta.branches[0].id}
            type="source"
            position={Position.Bottom}
            style={{ left: "28%", width: 12, height: 12, background: meta.branches[0].bg, border: `3px solid ${color.ink}`, bottom: -7 }}
          />
          <Handle
            id={meta.branches[1].id}
            type="source"
            position={Position.Bottom}
            style={{ left: "72%", width: 12, height: 12, background: meta.branches[1].bg, border: `3px solid ${color.ink}`, bottom: -7 }}
          />
        </>
      ) : nodeType !== "stop" ? (
        <Handle
          type="source"
          position={Position.Bottom}
          style={{ width: 12, height: 12, background: color.yellow, border: `3px solid ${color.ink}`, bottom: -7 }}
        />
      ) : null}
    </div>
  );
}

function makeNode(nodeType: AutomationNodeType) {
  function WorkflowNode(props: NodeProps) {
    return (
      <NodeShell
        nodeType={nodeType}
        data={props.data as RenderNodeData}
        selected={props.selected}
      />
    );
  }
  WorkflowNode.displayName = `WorkflowNode_${nodeType}`;
  return WorkflowNode;
}

export const automationNodeTypes = Object.fromEntries(
  (Object.keys(NODE_META) as AutomationNodeType[]).map((t) => [t, makeNode(t)]),
);
