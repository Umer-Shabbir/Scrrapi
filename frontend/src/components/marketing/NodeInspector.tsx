// Right-hand inspector drawer for the selected node on the canvas editor.

import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import AddIcon from "@mui/icons-material/Add";
import CloseIcon from "@mui/icons-material/Close";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import SendIcon from "@mui/icons-material/Send";
import { marketingApi } from "../../api/marketing";
import type {
  AutomationGraphNode,
  AutomationNodeData,
  AutomationNodeType,
  BackpressureMode,
  BatchDelayUnit,
  ConditionRuleType,
  EmailAccount,
  EmailTemplate,
  LeadSet,
  NodeRuntimeTelemetry,
  SampleLeadsResponse,
} from "../../types";
import { color, font, textColor } from "../../theme/neobrutalist";
import InlineWarning from "../neo/InlineWarning";
import NeoButton from "../neo/NeoButton";
import EmailTemplateFields from "./EmailTemplateFields";
import { DEFAULT_BATCH_BY_TYPE, NODE_META } from "./AutomationNodes";
import {
  CONDITION_RULE_META,
  DEFAULT_FIELD_BY_PARENT,
  getRulesForParents,
} from "./conditionCatalog";

const inputStyle: React.CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  border: `2.5px solid ${color.ink}`,
  background: color.white,
  padding: "7px 9px",
  fontFamily: font.body,
  fontSize: 12.5,
  color: color.ink,
};

const labelStyle: React.CSSProperties = {
  display: "block",
  fontFamily: font.body,
  fontWeight: 700,
  fontSize: 10.5,
  letterSpacing: "0.4px",
  textTransform: "uppercase",
  color: color.ink,
  marginBottom: 4,
};

const LEAD_FIELDS = [
  "email",
  "phone",
  "mobile_phone",
  "website",
  "decision_maker",
  "city",
  "state",
  "country",
  "category",
  "pain_points",
  "ai_icebreaker",
  "tech_stack",
  "sentiment_label",
  "facebook",
  "instagram",
  "linkedin",
  "tags",
];

interface NodeEdgeRef {
  id: string;
  nodeId: string;
  nodeLabel: string;
  handleLabel?: string;
}

interface NodeInspectorProps {
  automationId: string;
  node: AutomationGraphNode;
  isPreview?: boolean;
  runtime?: NodeRuntimeTelemetry;
  parentNodes?: { id: string; type: AutomationNodeType; label: string }[];
  incomingEdges?: NodeEdgeRef[];
  outgoingEdges?: NodeEdgeRef[];
  accounts: EmailAccount[];
  templates: EmailTemplate[];
  leadSets: LeadSet[];
  leadSetId: string | null;
  autoEnrollNewLeads: boolean;
  sampleLeadsData?: SampleLeadsResponse;
  onChangeAutomationMeta: (patch: { leadSetId?: string | null; autoEnrollNewLeads?: boolean }) => void;
  onUpdateNodeData: (nodeId: string, patch: Partial<AutomationNodeData>) => void;
  onAddNode?: () => void;
  onDeleteNode: (nodeId: string) => void;
  onDeleteEdge?: (edgeId: string) => void;
  onClose: () => void;
}

export default function NodeInspector({
  automationId,
  node,
  isPreview = false,
  runtime,
  parentNodes = [],
  incomingEdges = [],
  outgoingEdges = [],
  accounts,
  templates,
  leadSets,
  leadSetId,
  autoEnrollNewLeads,
  sampleLeadsData,
  onChangeAutomationMeta,
  onUpdateNodeData,
  onAddNode,
  onDeleteNode,
  onDeleteEdge,
  onClose,
}: NodeInspectorProps) {
  const [testTo, setTestTo] = useState("");
  const [testLeadId, setTestLeadId] = useState("");
  const [testMsg, setTestMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [showAllLeadRules, setShowAllLeadRules] = useState(false);
  const [showQueueDetail, setShowQueueDetail] = useState(false);
  const qc = useQueryClient();

  const nodeDefaults = DEFAULT_BATCH_BY_TYPE[node.type];

  const { data: queueDetail } = useQuery({
    queryKey: ["marketing-node-queues", automationId, node.id],
    queryFn: () => marketingApi.getNodeQueues(automationId, node.id),
    enabled: showQueueDetail && !isPreview,
    refetchInterval: showQueueDetail && !isPreview ? 5_000 : false,
  });

  const invalidateRuntime = () => {
    qc.invalidateQueries({ queryKey: ["marketing-automation", automationId] });
    qc.invalidateQueries({ queryKey: ["marketing-node-queues", automationId, node.id] });
  };

  const resetCooldownMut = useMutation({
    mutationFn: () => marketingApi.resetNodeCooldown(automationId, node.id),
    onSuccess: invalidateRuntime,
  });

  const togglePauseMut = useMutation({
    mutationFn: () => marketingApi.toggleNodePause(automationId, node.id),
    onSuccess: invalidateRuntime,
  });

  const releaseBatchMut = useMutation({
    mutationFn: () => marketingApi.releaseNodeBatch(automationId, node.id),
    onSuccess: invalidateRuntime,
  });

  const meta = NODE_META[node.type];
  const data = node.data ?? {};
  const compatibleAccounts =
    node.type === "send_gmail"
      ? accounts.filter((a) => a.provider === "gmail_oauth" || a.provider === "gmail_smtp")
      : node.type === "send_smtp"
        ? accounts.filter((a) => a.provider === "smtp_imap" || a.provider === "gmail_smtp")
        : accounts;

  const selectedPoolIds: string[] = Array.isArray(data.accountIds)
    ? data.accountIds.map(String)
    : data.accountId
      ? [String(data.accountId)]
      : [];

  const togglePoolAccount = (accId: string) => {
    const next = selectedPoolIds.includes(accId)
      ? selectedPoolIds.filter((id) => id !== accId)
      : [...selectedPoolIds, accId];
    patch({ accountIds: next, accountId: next[0] ?? "" });
  };

  const testNodeMutation = useMutation({
    mutationFn: () =>
      marketingApi.testNodeEmail(automationId, {
        accountId: String(selectedPoolIds[0] || data.accountId || ""),
        to: testTo.trim(),
        subject: String(data.subject || ""),
        bodyText: String(data.bodyText || ""),
        bodyHtml: String(data.bodyHtml || "").trim() || null,
        resultId: testLeadId || null,
      }),
    onSuccess: (res) => setTestMsg({ kind: "ok", text: `Sent test: "${res.subject}"` }),
    onError: (err: Error) => setTestMsg({ kind: "err", text: err.message }),
  });

  const patch = (next: Partial<AutomationNodeData>) => onUpdateNodeData(node.id, next);

  const tagsToStr = (arr: unknown) => (Array.isArray(arr) ? arr.join(", ") : "");
  const strToTags = (val: string) =>
    val
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

  return (
    <div
      style={{
        width: 390,
        maxWidth: "92vw",
        flexShrink: 0,
        borderLeft: `3px solid ${color.ink}`,
        background: color.bg,
        display: "flex",
        flexDirection: "column",
        height: "100%",
        overflow: "hidden",
      }}
    >
      {/* Header */}
      <div
        style={{
          background: meta.headerBg,
          color: meta.headerText,
          borderBottom: `3px solid ${color.ink}`,
          padding: "10px 14px",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <div style={{ fontFamily: font.head, fontSize: 15 }}>{meta.title}</div>
          {isPreview && (
            <span
              style={{
                border: `1.5px solid ${color.ink}`,
                background: color.white,
                color: color.ink,
                padding: "1px 5px",
                fontFamily: font.mono,
                fontWeight: 700,
                fontSize: 9.5,
                textTransform: "uppercase",
              }}
            >
              Preview
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          style={{
            border: `2px solid ${color.ink}`,
            background: color.white,
            color: color.ink,
            width: 28,
            height: 28,
            display: "grid",
            placeItems: "center",
            cursor: "pointer",
          }}
        >
          <CloseIcon sx={{ fontSize: 16 }} />
        </button>
      </div>

      {/* Scrollable body */}
      <div style={{ flex: 1, overflowY: "auto", padding: 14, display: "flex", flexDirection: "column", gap: 12 }}>
        <div>
          <label style={labelStyle}>Node Label</label>
          <input
            value={String(data.label ?? "")}
            onChange={(e) => patch({ label: e.target.value })}
            placeholder={meta.title}
            style={inputStyle}
          />
        </div>

        {/* Batch, Jitter, Backpressure & Queue Controls (applies to every node) */}
        <div
          style={{
            border: `2.5px solid ${color.ink}`,
            background: color.white,
            padding: 10,
            display: "flex",
            flexDirection: "column",
            gap: 8,
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ ...labelStyle, marginBottom: 0 }}>Batch &amp; Queue Controls</span>
            {runtime && (
              <span
                style={{
                  border: `1.5px solid ${color.ink}`,
                  background:
                    runtime.status === "paused" || runtime.status === "blocked"
                      ? color.pink
                      : runtime.status === "cooldown"
                        ? color.orange
                        : runtime.status === "processing"
                          ? color.blue
                          : color.green,
                  color: color.ink,
                  padding: "1px 5px",
                  fontFamily: font.mono,
                  fontSize: 9.5,
                  fontWeight: 700,
                  textTransform: "uppercase",
                }}
              >
                {runtime.status === "cooldown"
                  ? `COOL ${runtime.cooldownRemainingS}s`
                  : runtime.status === "blocked"
                    ? "BACKPRESSURE"
                    : runtime.status}
              </span>
            )}
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "0.9fr 0.9fr 1fr", gap: 6 }}>
            <div>
              <label style={{ ...labelStyle, fontSize: 9.5 }}>Batch Size</label>
              <input
                type="number"
                min={1}
                max={10000}
                step={1}
                value={Number(data.batchSize ?? nodeDefaults.batchSize)}
                onChange={(e) => {
                  const val = Math.max(1, Math.round(Number(e.target.value) || 1));
                  patch({ batchSize: val });
                }}
                style={{ ...inputStyle, padding: "5px 7px", fontFamily: font.mono }}
              />
            </div>
            <div>
              <label style={{ ...labelStyle, fontSize: 9.5 }}>Delay After</label>
              <input
                type="number"
                min={0}
                step="any"
                value={Number(data.batchDelayAmount ?? nodeDefaults.batchDelayAmount)}
                onChange={(e) => patch({ batchDelayAmount: Math.max(0, Number(e.target.value) || 0) })}
                style={{ ...inputStyle, padding: "5px 7px", fontFamily: font.mono }}
              />
            </div>
            <div>
              <label style={{ ...labelStyle, fontSize: 9.5 }}>Unit</label>
              <select
                value={String(data.batchDelayUnit ?? nodeDefaults.batchDelayUnit)}
                onChange={(e) => patch({ batchDelayUnit: e.target.value as BatchDelayUnit })}
                style={{ ...inputStyle, padding: "5px 6px" }}
              >
                <option value="seconds">Seconds</option>
                <option value="minutes">Minutes</option>
                <option value="hours">Hours</option>
                <option value="days">Days</option>
              </select>
            </div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
            <div>
              <label style={{ ...labelStyle, fontSize: 9.5 }}>Jitter Min (s)</label>
              <input
                type="number"
                min={0}
                step="any"
                value={Number(data.batchDelayJitterMin ?? 0)}
                onChange={(e) => patch({ batchDelayJitterMin: Math.max(0, Number(e.target.value) || 0) })}
                style={{ ...inputStyle, padding: "5px 7px", fontFamily: font.mono }}
              />
            </div>
            <div>
              <label style={{ ...labelStyle, fontSize: 9.5 }}>Jitter Max (s)</label>
              <input
                type="number"
                min={0}
                step="any"
                value={Number(data.batchDelayJitterMax ?? 0)}
                onChange={(e) => patch({ batchDelayJitterMax: Math.max(0, Number(e.target.value) || 0) })}
                style={{ ...inputStyle, padding: "5px 7px", fontFamily: font.mono }}
              />
            </div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1.2fr 0.8fr", gap: 6 }}>
            <div>
              <label style={{ ...labelStyle, fontSize: 9.5 }}>If Child Busy</label>
              <select
                value={String(data.backpressureMode ?? "outbox")}
                onChange={(e) => patch({ backpressureMode: e.target.value as BackpressureMode })}
                style={{ ...inputStyle, padding: "5px 6px", fontSize: 11.5 }}
              >
                <option value="outbox">Set aside FIFO (outbox)</option>
                <option value="strict_wait">Strict wait for child</option>
              </select>
            </div>
            <div>
              <label style={{ ...labelStyle, fontSize: 9.5 }}>Max Outbox (b)</label>
              <input
                type="number"
                min={0}
                step={1}
                placeholder="0=∞"
                value={Number(data.maxOutboxBatches ?? 0)}
                onChange={(e) => patch({ maxOutboxBatches: Math.max(0, Math.round(Number(e.target.value) || 0)) })}
                style={{ ...inputStyle, padding: "5px 7px", fontFamily: font.mono }}
              />
            </div>
          </div>

          <div>
            <label style={{ ...labelStyle, fontSize: 9.5 }}>Stuck Batch Item Timeout (min, 0 = off)</label>
            <input
              type="number"
              min={0}
              step="any"
              value={Number(data.batchItemTimeoutMinutes ?? 0)}
              onChange={(e) => patch({ batchItemTimeoutMinutes: Math.max(0, Number(e.target.value) || 0) })}
              style={{ ...inputStyle, padding: "5px 7px", fontFamily: font.mono }}
            />
          </div>

          {runtime && (
            <>
              <div
                style={{
                  borderTop: `1.5px solid ${color.rule}`,
                  paddingTop: 6,
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr 1fr",
                  gap: 4,
                  fontFamily: font.mono,
                  fontSize: 10,
                  color: color.ink,
                }}
              >
                <div>In Queue: <strong>{runtime.inboxCount}</strong></div>
                <div>In Batch: <strong>{runtime.inBatchCount}</strong></div>
                <div>Outbox: <strong>{runtime.outboxCount}</strong></div>
                <div>Batches: <strong>{runtime.totalBatchesProcessed}</strong></div>
                <div>Processed: <strong>{runtime.totalItemsProcessed}</strong></div>
                <div>Held b: <strong>{runtime.outboxBatches}</strong></div>
              </div>
              {(runtime.totalTimedOutItems ?? 0) > 0 && (
                <div style={{ fontFamily: font.mono, fontSize: 10, color: textColor.pink, fontWeight: 700 }}>
                  Timed out items: {runtime.totalTimedOutItems}
                </div>
              )}
              <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
                <button
                  type="button"
                  onClick={() => togglePauseMut.mutate()}
                  disabled={togglePauseMut.isPending}
                  style={{
                    border: `2px solid ${color.ink}`,
                    background: runtime.paused ? color.green : color.pink,
                    color: color.ink,
                    padding: "3px 7px",
                    fontFamily: font.mono,
                    fontSize: 9.5,
                    fontWeight: 700,
                    cursor: "pointer",
                  }}
                >
                  {runtime.paused ? "RESUME NODE" : "PAUSE NODE"}
                </button>
                <button
                  type="button"
                  onClick={() => resetCooldownMut.mutate()}
                  disabled={resetCooldownMut.isPending}
                  style={{
                    border: `2px solid ${color.ink}`,
                    background: color.yellow,
                    color: color.ink,
                    padding: "3px 7px",
                    fontFamily: font.mono,
                    fontSize: 9.5,
                    fontWeight: 700,
                    cursor: "pointer",
                  }}
                >
                  RESET COOLDOWN
                </button>
                {runtime.inBatchCount > 0 && (
                  <button
                    type="button"
                    onClick={() => releaseBatchMut.mutate()}
                    disabled={releaseBatchMut.isPending}
                    style={{
                      border: `2px solid ${color.ink}`,
                      background: color.orange,
                      color: color.ink,
                      padding: "3px 7px",
                      fontFamily: font.mono,
                      fontSize: 9.5,
                      fontWeight: 700,
                      cursor: "pointer",
                    }}
                  >
                    FORCE RETRY
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setShowQueueDetail((v) => !v)}
                  style={{
                    border: `2px solid ${color.ink}`,
                    background: showQueueDetail ? color.blue : color.sand,
                    color: showQueueDetail ? color.white : color.ink,
                    padding: "3px 7px",
                    fontFamily: font.mono,
                    fontSize: 9.5,
                    fontWeight: 700,
                    cursor: "pointer",
                  }}
                >
                  {showQueueDetail ? "HIDE QUEUES" : "INSPECT QUEUES"}
                </button>
              </div>
              {showQueueDetail && queueDetail && (
                <div
                  style={{
                    border: `2px solid ${color.ink}`,
                    background: color.bg,
                    padding: 6,
                    fontFamily: font.mono,
                    fontSize: 9.5,
                    maxHeight: 160,
                    overflowY: "auto",
                    display: "flex",
                    flexDirection: "column",
                    gap: 4,
                  }}
                >
                  {(["inBatch", "inbox", "outbox", "waitingInNode"] as const).map((bucket) => {
                    const list = queueDetail[bucket] ?? [];
                    if (!list.length) return null;
                    return (
                      <div key={bucket}>
                        <div style={{ fontWeight: 700, textTransform: "uppercase", color: color.ink }}>
                          {bucket === "waitingInNode" ? "Timer" : bucket} ({list.length})
                        </div>
                        {list.slice(0, 12).map((item) => (
                          <div key={`${bucket}-${item.enrollmentId}`} style={{ color: color.ink60, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                            #{item.batchSeq || 0} · {item.leadName || item.email || "Lead"}
                          </div>
                        ))}
                        {list.length > 12 && (
                          <div style={{ color: color.ink60 }}>…+{list.length - 12} more</div>
                        )}
                      </div>
                    );
                  })}
                  {queueDetail.inBatch.length === 0 &&
                    queueDetail.inbox.length === 0 &&
                    queueDetail.outbox.length === 0 &&
                    queueDetail.waitingInNode.length === 0 && (
                      <div style={{ color: color.ink60 }}>No items queued on this node.</div>
                    )}
                </div>
              )}
            </>
          )}
        </div>

        {/* START */}
        {node.type === "start" && (
          <>
            <div>
              <label style={labelStyle}>Assigned Lead Set</label>
              <select
                value={leadSetId ?? ""}
                onChange={(e) => onChangeAutomationMeta({ leadSetId: e.target.value || null })}
                style={inputStyle}
              >
                <option value="">Select a Lead Set…</option>
                {leadSets.map((ls) => (
                  <option key={ls.id} value={ls.id}>
                    {ls.name} ({ls.leadsCount} leads)
                  </option>
                ))}
              </select>
            </div>

            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={autoEnrollNewLeads}
                onChange={(e) => onChangeAutomationMeta({ autoEnrollNewLeads: e.target.checked })}
              />
              Auto-enroll newly added leads from this set
            </label>

            {sampleLeadsData && leadSetId && (
              <div style={{ border: `2px solid ${color.ink}`, background: color.white, padding: 10, fontFamily: font.mono, fontSize: 11.5 }}>
                <div>Total leads in set: <strong>{sampleLeadsData.totalInSet}</strong></div>
                <div>With email address: <strong>{sampleLeadsData.withEmailCount}</strong></div>
              </div>
            )}
            {sampleLeadsData && leadSetId && sampleLeadsData.totalInSet > 0 && sampleLeadsData.withEmailCount === 0 && (
              <InlineWarning>
                None of the leads in this Lead Set currently have an email address.
              </InlineWarning>
            )}
          </>
        )}

        {/* SEND GMAIL / SEND SMTP */}
        {(node.type === "send_gmail" || node.type === "send_smtp") && (
          <>
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <label style={{ ...labelStyle, marginBottom: 0 }}>
                  Sender Pool (select 1+ to rotate) *
                </label>
                <Link to="/marketing/accounts" style={{ fontFamily: font.body, fontSize: 11, fontWeight: 700, color: textColor.blue }}>
                  + Manage
                </Link>
              </div>
              <div style={{ border: `2.5px solid ${color.ink}`, background: color.white, padding: 6, display: "flex", flexDirection: "column", gap: 4, maxHeight: 140, overflowY: "auto" }}>
                {compatibleAccounts.map((acc) => {
                  const checked = selectedPoolIds.includes(acc.id);
                  return (
                    <label
                      key={acc.id}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        padding: "4px 6px",
                        background: checked ? color.yellow : "transparent",
                        cursor: "pointer",
                        fontFamily: font.body,
                        fontSize: 12,
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => togglePoolAccount(acc.id)}
                      />
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        <strong>{acc.label}</strong> ({acc.emailAddress})
                      </span>
                    </label>
                  );
                })}
              </div>
              {selectedPoolIds.length > 1 && (
                <div style={{ fontFamily: font.mono, fontSize: 10.5, color: color.ink60, marginTop: 4 }}>
                  Round-robin rotation active across {selectedPoolIds.length} inboxes.
                </div>
              )}
              {compatibleAccounts.length === 0 && (
                <div style={{ marginTop: 6 }}>
                  <InlineWarning>
                    <span style={{ fontSize: 11.5 }}>
                      No compatible sender account found. Connect one under{" "}
                      <Link to="/marketing/accounts">Email Accounts</Link>.
                    </span>
                  </InlineWarning>
                </div>
              )}
            </div>

            {templates.length > 0 && (
              <div>
                <label style={labelStyle}>Load from Template</label>
                <select
                  value=""
                  onChange={(e) => {
                    const tmpl = templates.find((t) => t.id === e.target.value);
                    if (tmpl) {
                      patch({
                        templateId: tmpl.id,
                        subject: tmpl.subject,
                        bodyText: tmpl.bodyText,
                        bodyHtml: tmpl.bodyHtml ?? "",
                      });
                    }
                  }}
                  style={inputStyle}
                >
                  <option value="">Insert a saved template…</option>
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <EmailTemplateFields
              compact
              subject={String(data.subject ?? "")}
              bodyText={String(data.bodyText ?? "")}
              bodyHtml={String(data.bodyHtml ?? "")}
              accountId={data.accountId ? String(data.accountId) : undefined}
              leadSetId={leadSetId}
              sampleLeads={sampleLeadsData?.items ?? []}
              onChange={(next) => patch(next)}
            />

            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={Boolean(data.replyInThread)}
                  onChange={(e) => patch({ replyInThread: e.target.checked })}
                />
                Reply in same email thread (for follow-ups)
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={Boolean(data.includeUnsubscribeHeader)}
                  onChange={(e) => patch({ includeUnsubscribeHeader: e.target.checked })}
                />
                Include List-Unsubscribe mailto header
              </label>
            </div>

            {/* Test Send */}
            <div style={{ border: `2px solid ${color.ink}`, background: color.white, padding: 10, display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 10.5, textTransform: "uppercase", color: color.ink }}>
                Send Test Email
              </div>
              <input
                type="email"
                value={testTo}
                onChange={(e) => setTestTo(e.target.value)}
                placeholder="your-inbox@example.com"
                style={{ ...inputStyle, padding: "6px 8px" }}
              />
              {(sampleLeadsData?.items.length ?? 0) > 0 && (
                <select
                  value={testLeadId}
                  onChange={(e) => setTestLeadId(e.target.value)}
                  style={{ ...inputStyle, padding: "6px 8px" }}
                >
                  <option value="">Render tokens with first lead</option>
                  {sampleLeadsData?.items.map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.name || "Lead"} {l.email ? `(${l.email})` : ""}
                    </option>
                  ))}
                </select>
              )}
              {testMsg && (
                <div style={{ fontFamily: font.body, fontSize: 11.5, fontWeight: 700, color: testMsg.kind === "ok" ? "#15803d" : color.pink }}>
                  {testMsg.text}
                </div>
              )}
              <NeoButton
                size="sm"
                variant="secondary"
                disabled={selectedPoolIds.length === 0 || !testTo.trim()}
                loading={testNodeMutation.isPending}
                onClick={() => {
                  setTestMsg(null);
                  testNodeMutation.mutate();
                }}
              >
                <SendIcon sx={{ fontSize: 14, mr: 0.5 }} />
                Send Test
              </NeoButton>
            </div>
          </>
        )}

        {/* DELAY */}
        {node.type === "delay" && (
          <>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <div>
                <label style={labelStyle}>Duration</label>
                <input
                  type="number"
                  min={0}
                  step="any"
                  value={Number(data.amount ?? 1)}
                  onChange={(e) => patch({ amount: Number(e.target.value) })}
                  style={inputStyle}
                />
              </div>
              <div>
                <label style={labelStyle}>Unit</label>
                <select
                  value={String(data.unit ?? "days")}
                  onChange={(e) => patch({ unit: e.target.value as "minutes" | "hours" | "days" })}
                  style={inputStyle}
                >
                  <option value="minutes">Minutes</option>
                  <option value="hours">Hours</option>
                  <option value="days">Days</option>
                </select>
              </div>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <div>
                <label style={labelStyle}>Jitter Min (mins)</label>
                <input
                  type="number"
                  min={0}
                  value={Number(data.jitterMinMinutes ?? 0)}
                  onChange={(e) => patch({ jitterMinMinutes: Number(e.target.value) })}
                  style={inputStyle}
                />
              </div>
              <div>
                <label style={labelStyle}>Jitter Max (mins)</label>
                <input
                  type="number"
                  min={0}
                  value={Number(data.jitterMaxMinutes ?? 0)}
                  onChange={(e) => patch({ jitterMaxMinutes: Number(e.target.value) })}
                  style={inputStyle}
                />
              </div>
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={Boolean(data.waitForSendWindow)}
                onChange={(e) => patch({ waitForSendWindow: e.target.checked })}
              />
              Clamp wake time into the automation&apos;s send window
            </label>
          </>
        )}

        {/* CONDITION (Dynamic based on connected parent node(s)) */}
        {node.type === "condition" && (() => {
          const parentTypes = Array.from(new Set(parentNodes.map((p) => p.type)));
          const parentRules = getRulesForParents(parentTypes, false);
          const availableRules = getRulesForParents(parentTypes, showAllLeadRules);
          const currentRule = (data.ruleType ?? parentRules[0] ?? "has_field") as ConditionRuleType;
          const ruleMeta = CONDITION_RULE_META[currentRule];
          const isMismatch = parentTypes.length > 0 && !availableRules.includes(currentRule);
          const suggestedField =
            parentTypes.map((pt) => DEFAULT_FIELD_BY_PARENT[pt]).find(Boolean) ?? "website";
          const selectRules = isMismatch ? [currentRule, ...availableRules] : availableRules;

          return (
            <>
              <div
                style={{
                  border: `2px solid ${color.ink}`,
                  background: color.sand,
                  padding: "6px 8px",
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                }}
              >
                <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 10, textTransform: "uppercase", color: color.ink60 }}>
                  {parentNodes.length > 0 ? "Options adapted to connected parent(s):" : "No parent connected yet"}
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
                  {parentNodes.length > 0 ? (
                    parentNodes.map((p) => (
                      <span
                        key={p.id}
                        style={{
                          border: `2px solid ${color.ink}`,
                          background: NODE_META[p.type]?.headerBg ?? color.white,
                          color: NODE_META[p.type]?.headerText ?? color.ink,
                          padding: "1px 6px",
                          fontFamily: font.mono,
                          fontSize: 10,
                          fontWeight: 700,
                        }}
                      >
                        {p.label || NODE_META[p.type]?.title || p.type}
                      </span>
                    ))
                  ) : (
                    <span style={{ fontFamily: font.mono, fontSize: 10, color: color.ink60 }}>
                      Showing general lead rules — connect a node to unlock step-specific rules.
                    </span>
                  )}
                </div>
              </div>

              {isMismatch && (
                <InlineWarning>
                  <div style={{ fontSize: 11.5, display: "flex", flexDirection: "column", gap: 4 }}>
                    <span>
                      Current rule <strong>{ruleMeta?.label ?? currentRule}</strong> is not specific
                      to the connected parent node.
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        const nextKey = parentRules[0] ?? "has_field";
                        const nextMeta = CONDITION_RULE_META[nextKey];
                        patch({
                          ruleType: nextKey,
                          field: nextMeta?.needsField ? suggestedField : undefined,
                          value: nextMeta?.defaultValue ?? "",
                        });
                      }}
                      style={{
                        alignSelf: "flex-start",
                        border: `2px solid ${color.ink}`,
                        background: color.yellow,
                        padding: "2px 8px",
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 10.5,
                        cursor: "pointer",
                      }}
                    >
                      Switch to {CONDITION_RULE_META[parentRules[0] ?? "has_field"]?.label}
                    </button>
                  </div>
                </InlineWarning>
              )}

              <div>
                <label style={labelStyle}>Rule</label>
                <select
                  value={currentRule}
                  onChange={(e) => {
                    const nextKey = e.target.value as ConditionRuleType;
                    const nextMeta = CONDITION_RULE_META[nextKey];
                    patch({
                      ruleType: nextKey,
                      field: nextMeta?.needsField ? (data.field || nextMeta.defaultField || suggestedField) : undefined,
                      value: nextMeta?.defaultValue ?? (nextMeta?.valueKind ? "" : undefined),
                    });
                  }}
                  style={inputStyle}
                >
                  {selectRules.map((ruleKey) => (
                    <option key={ruleKey} value={ruleKey}>
                      {CONDITION_RULE_META[ruleKey]?.label ?? ruleKey}
                    </option>
                  ))}
                </select>
              </div>

              {parentTypes.length > 0 && (
                <label style={{ display: "flex", alignItems: "center", gap: 6, fontFamily: font.body, fontSize: 11.5, cursor: "pointer", color: color.ink60 }}>
                  <input
                    type="checkbox"
                    checked={showAllLeadRules}
                    onChange={(e) => setShowAllLeadRules(e.target.checked)}
                  />
                  Also show general lead field / score / tag rules
                </label>
              )}

              {ruleMeta?.needsField && (
                <div>
                  <label style={labelStyle}>Lead Field</label>
                  <select
                    value={String(data.field ?? ruleMeta.defaultField ?? suggestedField)}
                    onChange={(e) => patch({ field: e.target.value })}
                    style={inputStyle}
                  >
                    {LEAD_FIELDS.map((f) => (
                      <option key={f} value={f}>
                        {f}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              {ruleMeta?.valueKind && (
                <div>
                  <label style={labelStyle}>{ruleMeta.valueLabel ?? "Match Value"}</label>
                  {ruleMeta.valueKind === "select" && ruleMeta.valueOptions ? (
                    <select
                      value={String(data.value ?? ruleMeta.defaultValue ?? ruleMeta.valueOptions[0]?.value ?? "")}
                      onChange={(e) => patch({ value: e.target.value })}
                      style={inputStyle}
                    >
                      {ruleMeta.valueOptions.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type={ruleMeta.valueKind === "number" ? "number" : "text"}
                      step={ruleMeta.valueKind === "number" ? "any" : undefined}
                      value={String(data.value ?? "")}
                      onChange={(e) => patch({ value: e.target.value })}
                      placeholder={ruleMeta.placeholder ?? ruleMeta.defaultValue ?? "Enter value"}
                      style={inputStyle}
                    />
                  )}
                </div>
              )}

              {ruleMeta?.supportsReplyWait && (
                <div>
                  <label style={labelStyle}>Wait up to (hours) for reply before evaluating</label>
                  <input
                    type="number"
                    min={0}
                    step="any"
                    value={Number(data.waitForReplyHours ?? 0)}
                    onChange={(e) => patch({ waitForReplyHours: Number(e.target.value) })}
                    style={inputStyle}
                  />
                  <div style={{ fontFamily: font.body, fontSize: 11, color: color.ink60, marginTop: 4 }}>
                    0 checks immediately. Turn off &ldquo;Stop on reply&rdquo; in Settings if you want replied leads to continue down this Condition branch.
                  </div>
                </div>
              )}
            </>
          );
        })()}

        {/* A/B SPLIT */}
        {node.type === "ab_split" && (
          <>
            <div>
              <label style={labelStyle}>
                Variant A Traffic: {Number(data.variantAPercent ?? 50)}% (Variant B: {100 - Number(data.variantAPercent ?? 50)}%)
              </label>
              <input
                type="range"
                min={5}
                max={95}
                step={5}
                value={Number(data.variantAPercent ?? 50)}
                onChange={(e) => patch({ variantAPercent: Number(e.target.value) })}
                style={{ width: "100%" }}
              />
            </div>
            <div style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
              Connect <strong>VAR A</strong> and <strong>VAR B</strong> handles to different email nodes to compare reply and bounce rates in Analytics.
            </div>
          </>
        )}

        {/* WEBHOOK */}
        {node.type === "webhook" && (
          <>
            <div>
              <label style={labelStyle}>Webhook URL *</label>
              <input
                value={String(data.url ?? "")}
                onChange={(e) => patch({ url: e.target.value })}
                placeholder="https://hooks.slack.com/services/..."
                style={{ ...inputStyle, fontFamily: font.mono }}
              />
            </div>
            <div>
              <label style={labelStyle}>Method</label>
              <select
                value={String(data.method ?? "POST")}
                onChange={(e) => patch({ method: e.target.value as "POST" | "PUT" | "PATCH" })}
                style={inputStyle}
              >
                <option value="POST">POST</option>
                <option value="PUT">PUT</option>
                <option value="PATCH">PATCH</option>
              </select>
            </div>
            <div>
              <label style={labelStyle}>Headers JSON (optional)</label>
              <textarea
                rows={2}
                value={String(data.headersJson ?? "")}
                onChange={(e) => patch({ headersJson: e.target.value })}
                placeholder='{"Authorization": "Bearer ..."}'
                style={{ ...inputStyle, fontFamily: font.mono, fontSize: 11.5 }}
              />
            </div>
            <div>
              <label style={labelStyle}>Body JSON (optional, supports {"{{tokens}}"})</label>
              <textarea
                rows={5}
                value={String(data.bodyJson ?? "")}
                onChange={(e) => patch({ bodyJson: e.target.value })}
                placeholder={'{"text": "Reached {{name}} ({{email}})"}'}
                style={{ ...inputStyle, fontFamily: font.mono, fontSize: 11.5 }}
              />
            </div>
            <div>
              <label style={labelStyle}>Save Response Fields (optional JSON map)</label>
              <textarea
                rows={2}
                value={
                  data.saveResponseFields
                    ? JSON.stringify(data.saveResponseFields)
                    : ""
                }
                onChange={(e) => {
                  const raw = e.target.value.trim();
                  if (!raw) {
                    patch({ saveResponseFields: undefined });
                    return;
                  }
                  try {
                    const parsed = JSON.parse(raw);
                    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                      patch({ saveResponseFields: parsed as Record<string, string> });
                    }
                  } catch {
                    // keep previous valid mapping while typing
                  }
                }}
                placeholder='{"email": "found_email", "decision_maker": "owner"}'
                style={{ ...inputStyle, fontFamily: font.mono, fontSize: 11 }}
              />
            </div>
          </>
        )}

        {/* ENRICHMENT, AI & CRM INSPECTORS */}
        {(node.type === "find_website" ||
          node.type === "registry_lookup" ||
          node.type === "xray_lookup" ||
          node.type === "deep_crawl" ||
          node.type === "ai_icebreaker") && (
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5 }}>
            <input
              type="checkbox"
              checked={Boolean(data.overwrite)}
              onChange={(e) => patch({ overwrite: e.target.checked })}
            />
            Overwrite existing field value if already present
          </label>
        )}

        {node.type === "deep_crawl" && (
          <div>
            <label style={labelStyle}>Max Pages per Site (1–50)</label>
            <input
              type="number"
              min={1}
              max={50}
              value={Number(data.maxPages ?? 10)}
              onChange={(e) => patch({ maxPages: Number(e.target.value) })}
              style={inputStyle}
            />
          </div>
        )}

        {node.type === "registry_lookup" && (
          <div>
            <label style={labelStyle}>Official Registry</label>
            <select
              value={String(data.registry ?? "auto")}
              onChange={(e) =>
                patch({ registry: e.target.value as "auto" | "nppes" | "companies_house" | "opencorporates" })
              }
              style={inputStyle}
            >
              <option value="auto">Auto-detect (UK→CH, US Medical→NPPES, else OC)</option>
              <option value="nppes">US NPPES Healthcare (Free, no key)</option>
              <option value="companies_house">UK Companies House (Free API key)</option>
              <option value="opencorporates">OpenCorporates (Global)</option>
            </select>
            <div style={{ marginTop: 6, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Keys managed in <Link to="/marketing/settings">Enrichment &amp; Keys</Link>.
            </div>
          </div>
        )}

        {node.type === "xray_lookup" && (
          <>
            <div>
              <label style={labelStyle}>Search API Provider</label>
              <select
                value={String(data.provider ?? "auto")}
                onChange={(e) => patch({ provider: e.target.value })}
                style={inputStyle}
              >
                <option value="auto">Auto (Serper → Brave → SerpAPI)</option>
                <option value="serper">Serper.dev</option>
                <option value="brave">Brave Search API</option>
                <option value="serpapi">SerpAPI</option>
              </select>
            </div>
            <div>
              <label style={labelStyle}>Title Keywords (OR clause)</label>
              <input
                value={String(data.titles ?? "")}
                onChange={(e) => patch({ titles: e.target.value })}
                placeholder="owner OR founder OR CEO OR president"
                style={inputStyle}
              />
            </div>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Uses public search indexes only (never touches LinkedIn directly). Configure keys in{" "}
              <Link to="/marketing/settings">Enrichment &amp; Keys</Link>.
            </div>
          </>
        )}

        {node.type === "pattern_verify" && (
          <>
            <div>
              <label style={labelStyle}>Bulk Verification Provider</label>
              <select
                value={String(data.provider ?? "auto")}
                onChange={(e) => patch({ provider: e.target.value })}
                style={inputStyle}
              >
                <option value="auto">Auto (configured key or MX-only)</option>
                <option value="millionverifier">MillionVerifier</option>
                <option value="zerobounce">ZeroBounce</option>
                <option value="neverbounce">NeverBounce</option>
                <option value="mx_only">Free MX-only (no API key)</option>
              </select>
            </div>
            <div>
              <label style={labelStyle}>Max Patterns to Check (1–7)</label>
              <input
                type="number"
                min={1}
                max={7}
                value={Number(data.maxCandidates ?? 5)}
                onChange={(e) => patch({ maxCandidates: Number(e.target.value) })}
                style={inputStyle}
              />
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={data.onlyIfMissingOrGeneric !== false}
                onChange={(e) => patch({ onlyIfMissingOrGeneric: e.target.checked })}
              />
              Only run if email is missing or generic (saves credits)
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={Boolean(data.acceptCatchAll)}
                onChange={(e) => patch({ acceptCatchAll: e.target.checked })}
              />
              Accept catch-all addresses if no strict valid hit
            </label>
          </>
        )}

        {node.type === "waterfall_enrich" && (
          <>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5 }}>
              <input
                type="checkbox"
                checked={data.onlyIfMissingOrGeneric !== false}
                onChange={(e) => patch({ onlyIfMissingOrGeneric: e.target.checked })}
              />
              Only run when email is missing or generic (recommended)
            </label>
            <div style={{ fontSize: 11.5, fontFamily: font.body, color: color.ink60 }}>
              Cascades through Hunter, Prospeo, Datagma, and Findymail using keys configured in{" "}
              <Link to="/settings">App Settings</Link>.
            </div>
          </>
        )}

        {node.type === "site_audit" && (
          <>
            <div>
              <label style={labelStyle}>Slow Load Threshold (ms)</label>
              <input
                type="number"
                min={500}
                max={15000}
                value={Number(data.slowThresholdMs ?? 2500)}
                onChange={(e) => patch({ slowThresholdMs: Number(e.target.value) })}
                style={inputStyle}
              />
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={data.addIssueTags !== false}
                onChange={(e) => patch({ addIssueTags: e.target.checked })}
              />
              Tag lead with detected issues (no-ssl, slow-site, no-analytics…)
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={Boolean(data.appendIssuesToPainPoints)}
                onChange={(e) => patch({ appendIssuesToPainPoints: e.target.checked })}
              />
              Append audit issues to lead Pain Points
            </label>
          </>
        )}

        {node.type === "clean_data" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input type="checkbox" checked={data.stripLegalSuffixes !== false} onChange={(e) => patch({ stripLegalSuffixes: e.target.checked })} />
              Strip legal suffixes (LLC, Inc., | taglines)
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input type="checkbox" checked={data.titleCaseCity !== false} onChange={(e) => patch({ titleCaseCity: e.target.checked })} />
              Title-case city names
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input type="checkbox" checked={data.normalizeWebsite !== false} onChange={(e) => patch({ normalizeWebsite: e.target.checked })} />
              Normalize website URLs
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input type="checkbox" checked={data.normalizePhones !== false} onChange={(e) => patch({ normalizePhones: e.target.checked })} />
              Format phone numbers consistently
            </label>
          </div>
        )}

        {node.type === "ai_qualifier" && (
          <div>
            <label style={labelStyle}>Qualification Criteria (Anthropic Claude) *</label>
            <textarea
              rows={5}
              value={String(data.criteria ?? "")}
              onChange={(e) => patch({ criteria: e.target.value })}
              placeholder="e.g. Qualify independent local plumbers or HVAC shops with rating >= 4.2 and an outdated/missing website. Disqualify national chains."
              style={{ ...inputStyle, resize: "vertical" }}
            />
          </div>
        )}

        {node.type === "move_to_lead_set" && (
          <>
            <div>
              <label style={labelStyle}>Target Lead Set *</label>
              <select
                value={String(data.targetLeadSetId ?? "")}
                onChange={(e) => patch({ targetLeadSetId: e.target.value })}
                style={inputStyle}
              >
                <option value="">Choose Lead Set…</option>
                {leadSets.map((ls) => (
                  <option key={ls.id} value={ls.id}>
                    {ls.name} ({ls.leadsCount} leads)
                  </option>
                ))}
              </select>
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5 }}>
              <input
                type="checkbox"
                checked={Boolean(data.removeFromSource)}
                onChange={(e) => patch({ removeFromSource: e.target.checked })}
              />
              Remove lead from source Lead Set (Move instead of Copy)
            </label>
          </>
        )}

        {node.type === "push_crm" && (
          <div>
            <label style={labelStyle}>CRM Provider</label>
            <select
              value={String(data.provider ?? "hubspot")}
              onChange={(e) => patch({ provider: e.target.value })}
              style={inputStyle}
            >
              <option value="hubspot">HubSpot</option>
              <option value="gohighlevel">GoHighLevel</option>
              <option value="pipedrive">Pipedrive</option>
            </select>
            <div style={{ marginTop: 6, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Connect credentials under <Link to="/integrations">Integrations</Link>.
            </div>
          </div>
        )}

        {/* UPDATE LEAD */}
        {node.type === "update_lead" && (
          <>
            <div>
              <label style={labelStyle}>Set Lead Status</label>
              <select
                value={String(data.setStatus ?? "")}
                onChange={(e) => patch({ setStatus: e.target.value as "" | "open" | "claimed" | "closed" })}
                style={inputStyle}
              >
                <option value="">Leave unchanged</option>
                <option value="open">open</option>
                <option value="claimed">claimed</option>
                <option value="closed">closed</option>
              </select>
            </div>
            <div>
              <label style={labelStyle}>Add Tags (comma-separated)</label>
              <input
                value={tagsToStr(data.addTags)}
                onChange={(e) => patch({ addTags: strToTags(e.target.value) })}
                placeholder="contacted, warm"
                style={inputStyle}
              />
            </div>
            <div>
              <label style={labelStyle}>Remove Tags (comma-separated)</label>
              <input
                value={tagsToStr(data.removeTags)}
                onChange={(e) => patch({ removeTags: strToTags(e.target.value) })}
                placeholder="cold"
                style={inputStyle}
              />
            </div>
            <div>
              <label style={labelStyle}>Suppressed Flag</label>
              <select
                value={
                  data.setSuppressed === true
                    ? "true"
                    : data.setSuppressed === false
                      ? "false"
                      : ""
                }
                onChange={(e) =>
                  patch({
                    setSuppressed:
                      e.target.value === "" ? null : e.target.value === "true",
                  })
                }
                style={inputStyle}
              >
                <option value="">Leave unchanged</option>
                <option value="true">Mark Suppressed</option>
                <option value="false">Clear Suppressed</option>
              </select>
            </div>
          </>
        )}
        {/* Connections (disconnect any single incoming/outgoing wire) */}
        {onDeleteEdge && (incomingEdges.length > 0 || outgoingEdges.length > 0) && (
          <div style={{ borderTop: `1px solid ${color.rule}`, paddingTop: 12, marginTop: 4, display: "flex", flexDirection: "column", gap: 6 }}>
            <label style={{ ...labelStyle, marginBottom: 2 }}>
              Connections ({incomingEdges.length + outgoingEdges.length})
            </label>
            {incomingEdges.map((edge) => (
              <div
                key={edge.id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                  padding: "4px 6px",
                  background: color.sand,
                  fontFamily: font.body,
                  fontSize: 12,
                  color: color.ink,
                }}
              >
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 }}>
                  <span style={{ color: color.ink60, marginRight: 5 }}>←</span>
                  {edge.nodeLabel}
                  {edge.handleLabel && (
                    <span style={{ marginLeft: 5, fontFamily: font.mono, fontSize: 10, fontWeight: 700, color: color.ink60 }}>
                      {edge.handleLabel}
                    </span>
                  )}
                </span>
                <button
                  type="button"
                  title="Disconnect this connection"
                  aria-label={`Disconnect from ${edge.nodeLabel}`}
                  onClick={() => onDeleteEdge(edge.id)}
                  style={{
                    border: "none",
                    background: "transparent",
                    padding: "0 2px",
                    cursor: "pointer",
                    fontSize: 11,
                    fontWeight: 700,
                    color: color.ink60,
                    flexShrink: 0,
                  }}
                >
                  ✕
                </button>
              </div>
            ))}
            {outgoingEdges.map((edge) => (
              <div
                key={edge.id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                  padding: "4px 6px",
                  background: color.sand,
                  fontFamily: font.body,
                  fontSize: 12,
                  color: color.ink,
                }}
              >
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 }}>
                  <span style={{ color: color.ink60, marginRight: 5 }}>→</span>
                  {edge.nodeLabel}
                  {edge.handleLabel && (
                    <span style={{ marginLeft: 5, fontFamily: font.mono, fontSize: 10, fontWeight: 700, color: color.ink60 }}>
                      {edge.handleLabel}
                    </span>
                  )}
                </span>
                <button
                  type="button"
                  title="Disconnect this connection"
                  aria-label={`Disconnect from ${edge.nodeLabel}`}
                  onClick={() => onDeleteEdge(edge.id)}
                  style={{
                    border: "none",
                    background: "transparent",
                    padding: "0 2px",
                    cursor: "pointer",
                    fontSize: 11,
                    fontWeight: 700,
                    color: color.ink60,
                    flexShrink: 0,
                  }}
                >
                  ✕
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Footer Actions */}
      {isPreview && onAddNode ? (
        <div style={{ borderTop: `3px solid ${color.ink}`, padding: 12, background: color.white, display: "flex", gap: 8 }}>
          <div style={{ flex: 1 }}>
            <NeoButton size="sm" variant="primary" fullWidth onClick={onAddNode}>
              <AddIcon sx={{ fontSize: 16, mr: 0.4 }} />
              Add Node
            </NeoButton>
          </div>
          <NeoButton size="sm" variant="destructive" onClick={onClose}>
            <DeleteOutlineIcon sx={{ fontSize: 15 }} />
          </NeoButton>
        </div>
      ) : node.type !== "start" ? (
        <div style={{ borderTop: `3px solid ${color.ink}`, padding: 12, background: color.white }}>
          <NeoButton
            size="sm"
            variant="destructive"
            fullWidth
            onClick={() => onDeleteNode(node.id)}
          >
            <DeleteOutlineIcon sx={{ fontSize: 15, mr: 0.5 }} />
            Delete Node
          </NeoButton>
        </div>
      ) : null}
    </div>
  );
}
