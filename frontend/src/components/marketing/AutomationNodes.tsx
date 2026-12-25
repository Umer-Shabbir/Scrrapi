// Custom neobrutalist @xyflow/react node components for the Automation Canvas.

import { Handle, Position, type NodeProps } from "@xyflow/react";
import AccountBalanceIcon from "@mui/icons-material/AccountBalance";
import AlternateEmailIcon from "@mui/icons-material/AlternateEmail";
import AutoAwesomeIcon from "@mui/icons-material/AutoAwesome";
import CallSplitIcon from "@mui/icons-material/CallSplit";
import CleaningServicesIcon from "@mui/icons-material/CleaningServices";
import CloudSyncIcon from "@mui/icons-material/CloudSync";
import EditNoteIcon from "@mui/icons-material/EditNote";
import FilterAltIcon from "@mui/icons-material/FilterAlt";
import FlagIcon from "@mui/icons-material/Flag";
import LanguageIcon from "@mui/icons-material/Language";
import LayersIcon from "@mui/icons-material/Layers";
import MailIcon from "@mui/icons-material/Mail";
import ManageSearchIcon from "@mui/icons-material/ManageSearch";
import MemoryIcon from "@mui/icons-material/Memory";
import PlayCircleIcon from "@mui/icons-material/PlayCircle";
import PsychologyIcon from "@mui/icons-material/Psychology";
import ScheduleIcon from "@mui/icons-material/Schedule";
import ScienceIcon from "@mui/icons-material/Science";
import SecurityIcon from "@mui/icons-material/Security";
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
  start: { title: "START", headerBg: color.green, headerText: color.ink, Icon: PlayCircleIcon },
  send_gmail: { title: "SEND GMAIL", headerBg: color.yellow, headerText: color.ink, Icon: MailIcon },
  send_smtp: { title: "SEND SMTP", headerBg: color.blue, headerText: color.ink, Icon: AlternateEmailIcon },
  delay: { title: "DELAY / WAIT", headerBg: color.orange, headerText: color.ink, Icon: ScheduleIcon },
  condition: {
    title: "CONDITION",
    headerBg: color.purple,
    headerText: color.ink,
    Icon: CallSplitIcon,
    branches: [
      { id: "true", label: "TRUE", bg: color.green },
      { id: "false", label: "FALSE", bg: color.pink },
    ],
  },
  ab_split: {
    title: "A/B SPLIT",
    headerBg: color.yellow,
    headerText: color.ink,
    Icon: ScienceIcon,
    branches: [
      { id: "a", label: "VAR A", bg: color.blue },
      { id: "b", label: "VAR B", bg: color.orange },
    ],
  },
  webhook: { title: "HTTP / WEBHOOK", headerBg: color.ink, headerText: color.white, Icon: WebhookIcon },
  update_lead: { title: "UPDATE LEAD", headerBg: color.sand, headerText: color.ink, Icon: EditNoteIcon },
  stop: { title: "STOP / END", headerBg: color.pink, headerText: color.ink, Icon: FlagIcon },
  // Enrichment
  find_website: { title: "FIND WEBSITE", headerBg: "#a5f3fc", headerText: color.ink, Icon: LanguageIcon },
  deep_crawl: { title: "DEEP SITE CRAWL", headerBg: "#7dd3fc", headerText: color.ink, Icon: TravelExploreIcon },
  registry_lookup: { title: "REGISTRY LOOKUP", headerBg: "#bbf7d0", headerText: color.ink, Icon: AccountBalanceIcon },
  xray_lookup: { title: "X-RAY LINKEDIN", headerBg: "#fde68a", headerText: color.ink, Icon: ManageSearchIcon },
  pattern_verify: { title: "PATTERN + VERIFY", headerBg: "#86efac", headerText: color.ink, Icon: VerifiedUserIcon },
  waterfall_enrich: { title: "WATERFALL API", headerBg: "#fed7aa", headerText: color.ink, Icon: WaterfallChartIcon },
  check_generic_email: {
    title: "CHECK GENERIC",
    headerBg: "#e9d5ff",
    headerText: color.ink,
    Icon: FilterAltIcon,
    branches: [
      { id: "generic", label: "GENERIC", bg: color.orange },
      { id: "personal", label: "PERSONAL", bg: color.green },
    ],
  },
  verify_email_mx: {
    title: "VERIFY EMAIL MX",
    headerBg: "#c7d2fe",
    headerText: color.ink,
    Icon: SecurityIcon,
    branches: [
      { id: "valid", label: "VALID", bg: color.green },
      { id: "invalid", label: "INVALID", bg: color.pink },
    ],
  },
  tech_fingerprint: { title: "TECH STACK", headerBg: "#e5e7eb", headerText: color.ink, Icon: MemoryIcon },
  site_audit: { title: "SITE AUDIT", headerBg: "#fecaca", headerText: color.ink, Icon: SecurityIcon },
  clean_data: { title: "CLEAN DATA", headerBg: "#d9f99d", headerText: color.ink, Icon: CleaningServicesIcon },
  // AI
  ai_icebreaker: { title: "AI ICEBREAKER", headerBg: color.purple, headerText: color.ink, Icon: AutoAwesomeIcon },
  ai_qualifier: {
    title: "AI QUALIFIER",
    headerBg: color.purple,
    headerText: color.ink,
    Icon: PsychologyIcon,
    branches: [
      { id: "qualified", label: "FIT", bg: color.green },
      { id: "disqualified", label: "NO FIT", bg: color.pink },
    ],
  },
  // CRM / Segmentation
  move_to_lead_set: { title: "MOVE TO SET", headerBg: color.yellow, headerText: color.ink, Icon: LayersIcon },
  push_crm: { title: "PUSH TO CRM", headerBg: color.blue, headerText: color.white, Icon: CloudSyncIcon },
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
  AutomationNodeType,
  { batchSize: number; batchDelayAmount: number; batchDelayUnit: BatchDelayUnit }
> = {
  start: { batchSize: 50, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  stop: { batchSize: 50, batchDelayAmount: 0, batchDelayUnit: "seconds" },
  send_gmail: { batchSize: 5, batchDelayAmount: 60, batchDelayUnit: "seconds" },
  send_smtp: { batchSize: 5, batchDelayAmount: 60, batchDelayUnit: "seconds" },
  deep_crawl: { batchSize: 3, batchDelayAmount: 15, batchDelayUnit: "seconds" },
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

function formatBatchBadge(nodeType: AutomationNodeType, data: RenderNodeData): string {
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
  if (type === "send_gmail" || type === "send_smtp") {
    const poolCount = Array.isArray(data.accountIds) ? data.accountIds.length : data.accountId ? 1 : 0;
    const acc =
      poolCount > 1
        ? `Pool: ${poolCount} accounts (rotating)`
        : data._accountLabel || (data.accountId ? "Selected account" : "No account");
    const subj = data.subject ? `"${String(data.subject).slice(0, 34)}"` : "No subject yet";
    return `${acc}\n${subj}`;
  }
  if (type === "delay") {
    return `Wait ${data.amount ?? 1} ${data.unit ?? "days"}${data.waitForSendWindow ? " · window" : ""}`;
  }
  if (type === "ab_split") {
    const pctA = Number(data.variantAPercent ?? 50);
    return `Split ${pctA}% A / ${100 - pctA}% B`;
  }
  if (type === "webhook") return `${data.method || "POST"} ${String(data.url || "No URL").slice(0, 30)}`;
  if (type === "deep_crawl") return `Crawl up to ${data.maxPages ?? 10} pages`;
  if (type === "registry_lookup") return `Mode: ${data.registry || "auto"}`;
  if (type === "xray_lookup") return `Search: ${data.provider || "auto"}`;
  if (type === "pattern_verify") return `Verify: ${data.provider || "auto"} (max ${data.maxCandidates ?? 5})`;
  if (type === "waterfall_enrich") {
    return data.onlyIfMissingOrGeneric === false ? "Always run cascade" : "Only missing / generic";
  }
  if (type === "check_generic_email") return "Role-based vs personal";
  if (type === "verify_email_mx") return "Check domain MX records";
  if (type === "tech_fingerprint") return "Detect CMS & pixels";
  if (type === "site_audit") return "SSL, speed, mobile, form";
  if (type === "clean_data") return "Strip LLC, clean city/phone";
  if (type === "ai_icebreaker") return "Generate Claude opener";
  if (type === "ai_qualifier") return String(data.criteria || "Add criteria…").slice(0, 38);
  if (type === "move_to_lead_set") {
    return `${data.removeFromSource ? "Move" : "Copy"} → ${data._targetSetLabel || "select set"}`;
  }
  if (type === "push_crm") return `Sync to ${data.provider || "hubspot"}`;
  if (type === "condition") {
    return describeConditionRule(data.ruleType, data.field, data.value);
  }
  if (type === "update_lead") {
    const parts: string[] = [];
    if (data.setStatus) parts.push(`status→${data.setStatus}`);
    if (Array.isArray(data.addTags) && data.addTags.length) parts.push(`+${data.addTags.join(",")}`);
    if (Array.isArray(data.removeTags) && data.removeTags.length) parts.push(`-${data.removeTags.join(",")}`);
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
      {nodeType !== "start" && (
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
        <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 10.5, letterSpacing: "0.35px" }}>
          <Icon sx={{ fontSize: 15 }} />
          {meta.title}
        </div>
        {count > 0 && (
          <span style={{ background: color.ink, color: color.white, padding: "1px 6px", fontSize: 10, fontFamily: font.mono, fontWeight: 700 }}>
            {count}
          </span>
        )}
      </div>

      <div style={{ padding: "10px 12px", display: "flex", flexDirection: "column", gap: 4 }}>
        <div style={{ fontWeight: 700, fontSize: 13, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {data.label || meta.title}
        </div>
        <div style={{ fontFamily: font.mono, fontSize: 10.5, color: color.ink60, whiteSpace: "pre-line", lineHeight: 1.35, wordBreak: "break-word" }}>
          {summarize(nodeType, data)}
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 2 }}>
          <span
            title="Batch size and post-batch delay"
            style={{
              border: `1.5px solid ${color.ink}`,
              background: color.sand,
              color: color.ink,
              padding: "1px 5px",
              fontFamily: font.mono,
              fontSize: 9.5,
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
                color: color.ink,
                padding: "1px 5px",
                fontFamily: font.mono,
                fontSize: 9.5,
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
                color: color.ink,
                padding: "1px 5px",
                fontFamily: font.mono,
                fontSize: 9.5,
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
                color: color.ink,
                padding: "1px 5px",
                fontFamily: font.mono,
                fontSize: 9.5,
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
                color: color.ink,
                padding: "1px 5px",
                fontFamily: font.mono,
                fontSize: 9.5,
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
                color: color.ink,
                padding: "1px 5px",
                fontFamily: font.mono,
                fontSize: 9.5,
                fontWeight: 700,
              }}
            >
              OUT {data._runtime!.outboxCount}
              {data._runtime!.outboxBatches > 1 ? ` (${data._runtime!.outboxBatches}b)` : ""}
            </span>
          )}
        </div>
        {hasError && <div style={{ fontSize: 10, fontWeight: 700, color: textColor.pink }}>⚠ NEEDS CONFIG</div>}
      </div>

      {meta.branches ? (
        <>
          <div style={{ display: "flex", justifyContent: "space-between", padding: "4px 14px 8px", fontFamily: font.mono, fontSize: 9.5, fontWeight: 700 }}>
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
