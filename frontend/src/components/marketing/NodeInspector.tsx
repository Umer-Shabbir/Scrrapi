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
  SocialAccount,
} from "../../types";
import { color, font, textColor } from "../../theme/neobrutalist";
import InlineWarning from "../neo/InlineWarning";
import NeoButton from "../neo/NeoButton";
import { DEFAULT_BATCH_BY_TYPE, NODE_META } from "./AutomationNodes";
import {
  CONDITION_RULE_META,
  DEFAULT_FIELD_BY_PARENT,
  getRulesForParents,
} from "./conditionCatalog";
import {
  LeadScoreOpInspector,
  ScheduleTriggerInspector,
  SendWhatsAppInspector,
  SheetsAppendInspector,
  SocialDmInspector,
} from "./NewNodeInspectors";
import SocialScraperInspector from "./SocialScraperInspector";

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
  fontSize: 11,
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
  socialAccounts?: SocialAccount[];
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

const ALLOWED_WEBHOOK_SAVE_FIELDS = new Set([
  "email",
  "phone",
  "mobile_phone",
  "website",
  "decision_maker",
  "linkedin",
  "tech_stack",
  "pain_points",
  "tags",
]);

function WebhookInspector({
  data,
  patch,
}: {
  data: AutomationNodeData;
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const [mapDraft, setMapDraft] = useState<string>(() =>
    data.saveResponseFields ? JSON.stringify(data.saveResponseFields, null, 2) : ""
  );
  const [mapError, setMapError] = useState<string | null>(null);

  const rawHeaders = String(data.headersJson ?? "").trim();
  let headersError: string | null = null;
  if (rawHeaders) {
    try {
      const parsed = JSON.parse(rawHeaders);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        headersError = "Headers must be a JSON object.";
      }
    } catch {
      headersError = "Headers JSON is invalid.";
    }
  }

  const rawBody = String(data.bodyJson ?? "").trim();
  let bodyError: string | null = null;
  let bodyPlainTextNote = false;
  if (rawBody) {
    if (rawBody.startsWith("{") || rawBody.startsWith("[")) {
      try {
        JSON.parse(rawBody);
      } catch {
        bodyError = "Body looks like JSON but failed to parse.";
      }
    } else {
      bodyPlainTextNote = true;
    }
  }

  const unsupportedKeys = (() => {
    if (!data.saveResponseFields || typeof data.saveResponseFields !== "object") return [];
    return Object.keys(data.saveResponseFields).filter(
      (k) => !ALLOWED_WEBHOOK_SAVE_FIELDS.has(k)
    );
  })();

  const handleMapChange = (next: string) => {
    setMapDraft(next);
    const trimmed = next.trim();
    if (!trimmed) {
      setMapError(null);
      patch({ saveResponseFields: undefined });
      return;
    }
    try {
      const parsed = JSON.parse(trimmed);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setMapError("Must be a JSON object mapping lead field → response key.");
        return;
      }
      setMapError(null);
      patch({ saveResponseFields: parsed as Record<string, string> });
    } catch {
      setMapError("Invalid JSON — previous valid mapping is kept until fixed.");
    }
  };

  return (
    <>
      <div>
        <label style={labelStyle}>Webhook URL *</label>
        <input
          value={String(data.url ?? "")}
          onChange={(e) => patch({ url: e.target.value })}
          placeholder="https://hooks.slack.com/services/..."
          style={{ ...inputStyle, fontFamily: font.mono }}
        />
        <div style={{ marginTop: 4, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
          Public http/https hosts only; private/loopback IPs and redirects are blocked.
        </div>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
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
          <label style={labelStyle}>Timeout (sec)</label>
          <input
            type="number"
            min={1}
            max={30}
            value={data.timeoutSeconds ?? 12}
            onChange={(e) => {
              const v = Number(e.target.value);
              patch({
                timeoutSeconds: Number.isFinite(v)
                  ? Math.max(1, Math.min(30, Math.round(v)))
                  : 12,
              });
            }}
            style={inputStyle}
          />
        </div>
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
        {headersError && <InlineWarning>{headersError}</InlineWarning>}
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
        {bodyError && <InlineWarning>{bodyError}</InlineWarning>}
        {!bodyError && bodyPlainTextNote && (
          <div style={{ marginTop: 4, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
            Non-JSON body will be sent as <code>{'{"text": "..."}'}</code>.
          </div>
        )}
        <div style={{ marginTop: 4, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
          Valid JSON templates render <code>{"{{tokens}}"}</code> inside string values so quotes/newlines never break JSON.
        </div>
      </div>
      <div>
        <label style={labelStyle}>Save Response Fields (optional JSON map)</label>
        <textarea
          rows={3}
          value={mapDraft}
          onChange={(e) => handleMapChange(e.target.value)}
          placeholder={'{\n  "email": "data.email",\n  "decision_maker": "owner"\n}'}
          style={{ ...inputStyle, fontFamily: font.mono, fontSize: 11 }}
        />
        {mapError && <InlineWarning>{mapError}</InlineWarning>}
        {!mapError && unsupportedKeys.length > 0 && (
          <InlineWarning>
            Ignored unsupported field(s): {unsupportedKeys.join(", ")}.
          </InlineWarning>
        )}
        <div style={{ marginTop: 4, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
          Supports dotted paths (e.g. <code>data.email</code>). Allowed: email, phone, mobile_phone,
          website, decision_maker, linkedin, tech_stack, pain_points, tags.
        </div>
      </div>
      <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5 }}>
        <input
          type="checkbox"
          checked={data.overwrite !== false}
          onChange={(e) => patch({ overwrite: e.target.checked })}
        />
        <span>Overwrite existing lead fields when mapping response</span>
      </label>
    </>
  );
}

function parseTagDraft(val: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const part of val.split(",")) {
    const cleaned = part.replace(/\s+/g, " ").trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (!seen.has(key)) {
      out.push(cleaned);
      seen.add(key);
    }
  }
  return out;
}

function UpdateLeadInspector({
  data,
  patch,
}: {
  data: AutomationNodeData;
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const [addDraft, setAddDraft] = useState<string>(() =>
    Array.isArray(data.addTags) ? data.addTags.join(", ") : ""
  );
  const [removeDraft, setRemoveDraft] = useState<string>(() =>
    Array.isArray(data.removeTags) ? data.removeTags.join(", ") : ""
  );

  const addTags = parseTagDraft(addDraft);
  const removeTags = parseTagDraft(removeDraft);
  const removeSet = new Set(removeTags.map((t) => t.toLowerCase()));
  const overlap = addTags.filter((t) => removeSet.has(t.toLowerCase()));
  const isNoOp =
    !data.setStatus &&
    addTags.length === 0 &&
    removeTags.length === 0 &&
    (data.setSuppressed === undefined || data.setSuppressed === null);

  return (
    <>
      <div>
        <label style={labelStyle}>Set Lead Status</label>
        <select
          value={String(data.setStatus ?? "")}
          onChange={(e) =>
            patch({ setStatus: e.target.value as "" | "open" | "claimed" | "closed" })
          }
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
          value={addDraft}
          onChange={(e) => {
            setAddDraft(e.target.value);
            patch({ addTags: parseTagDraft(e.target.value) });
          }}
          placeholder="contacted, warm"
          style={inputStyle}
        />
      </div>
      <div>
        <label style={labelStyle}>Remove Tags (comma-separated)</label>
        <input
          value={removeDraft}
          onChange={(e) => {
            setRemoveDraft(e.target.value);
            patch({ removeTags: parseTagDraft(e.target.value) });
          }}
          placeholder="cold"
          style={inputStyle}
        />
      </div>
      {overlap.length > 0 && (
        <InlineWarning>
          Tag(s) in both Add and Remove (Add wins): {overlap.join(", ")}.
        </InlineWarning>
      )}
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
              setSuppressed: e.target.value === "" ? null : e.target.value === "true",
            })
          }
          style={inputStyle}
        >
          <option value="">Leave unchanged</option>
          <option value="true">Mark Suppressed</option>
          <option value="false">Clear Suppressed</option>
        </select>
      </div>
      {isNoOp && (
        <InlineWarning>
          No status, tag, or suppression changes configured — this node will be a no-op.
        </InlineWarning>
      )}
      <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60, lineHeight: 1.45 }}>
        Tags are deduplicated case-insensitively, removals run before additions, and the total tag
        list is capped at 500 chars on whole-tag boundaries. Marking a lead suppressed blocks future
        sends in automations.
      </div>
    </>
  );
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
  socialAccounts = [],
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

  const nodeDefaults =
    node.type === "start" || node.type === "schedule_trigger" || node.type === "stop"
      ? null
      : DEFAULT_BATCH_BY_TYPE[node.type];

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
                fontSize: 11,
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

        {/* Batch, Jitter, Backpressure & Queue Controls (worker nodes only) */}
        {(node.type === "start" || node.type === "schedule_trigger") && runtime && (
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
              <span style={{ ...labelStyle, marginBottom: 0 }}>Lead Pool</span>
              <span
                style={{
                  border: `1.5px solid ${color.ink}`,
                  background: runtime.paused ? color.pink : color.green,
                  color: color.onAccent,
                  padding: "1px 5px",
                  fontFamily: font.mono,
                  fontSize: 11,
                  fontWeight: 700,
                  textTransform: "uppercase",
                }}
              >
                {runtime.paused ? "paused" : "ready"}
              </span>
            </div>
            <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink }}>
              Waiting in pool: <strong>{runtime.inboxCount}</strong>
            </div>
            <div style={{ fontFamily: font.body, fontSize: 11, color: color.ink60, lineHeight: 1.35 }}>
              The next node pulls leads from this pool using its own batch size and delay.
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
              <button
                type="button"
                onClick={() => togglePauseMut.mutate()}
                disabled={togglePauseMut.isPending}
                style={{
                  border: `2px solid ${color.ink}`,
                  background: runtime.paused ? color.green : color.pink,
                  color: color.onAccent,
                  padding: "3px 7px",
                  fontFamily: font.mono,
                  fontSize: 11,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                {runtime.paused ? "RESUME POOL" : "PAUSE POOL"}
              </button>
              <button
                type="button"
                onClick={() => setShowQueueDetail((v) => !v)}
                style={{
                  border: `2px solid ${color.ink}`,
                  background: showQueueDetail ? color.blue : color.sand,
                  color: showQueueDetail ? color.onAccent : color.ink,
                  padding: "3px 7px",
                  fontFamily: font.mono,
                  fontSize: 11,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                {showQueueDetail ? "HIDE POOL" : "INSPECT POOL"}
              </button>
            </div>
            {showQueueDetail && queueDetail && (
              <div
                style={{
                  border: `2px solid ${color.ink}`,
                  background: color.bg,
                  padding: 6,
                  fontFamily: font.mono,
                  fontSize: 11,
                  maxHeight: 160,
                  overflowY: "auto",
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                }}
              >
                {queueDetail.inbox.length > 0 ? (
                  <>
                    <div style={{ fontWeight: 700, textTransform: "uppercase", color: color.ink }}>
                      Waiting ({queueDetail.inbox.length})
                    </div>
                    {queueDetail.inbox.slice(0, 12).map((item) => (
                      <div key={`pool-${item.enrollmentId}`} style={{ color: color.ink60, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                        {item.leadName || item.email || "Lead"}
                      </div>
                    ))}
                    {queueDetail.inbox.length > 12 && (
                      <div style={{ color: color.ink60 }}>…+{queueDetail.inbox.length - 12} more</div>
                    )}
                  </>
                ) : (
                  <div style={{ color: color.ink60 }}>No leads waiting in the Start pool.</div>
                )}
              </div>
            )}
          </div>
        )}

        {nodeDefaults && (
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
                  fontSize: 11,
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
              <label style={{ ...labelStyle, fontSize: 11 }}>Batch Size</label>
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
              <label style={{ ...labelStyle, fontSize: 11 }}>Delay After</label>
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
              <label style={{ ...labelStyle, fontSize: 11 }}>Unit</label>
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
              <label style={{ ...labelStyle, fontSize: 11 }}>Jitter Min (s)</label>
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
              <label style={{ ...labelStyle, fontSize: 11 }}>Jitter Max (s)</label>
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
              <label style={{ ...labelStyle, fontSize: 11 }}>If Child Busy</label>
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
              <label style={{ ...labelStyle, fontSize: 11 }}>Max Outbox (b)</label>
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
            <label style={{ ...labelStyle, fontSize: 11 }}>Stuck Batch Item Timeout (min, 0 = off)</label>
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
                  fontSize: 11,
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
                <div style={{ fontFamily: font.mono, fontSize: 11, color: textColor.pink, fontWeight: 700 }}>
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
                    color: color.onAccent,
                    padding: "3px 7px",
                    fontFamily: font.mono,
                    fontSize: 11,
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
                    color: color.onAccent,
                    padding: "3px 7px",
                    fontFamily: font.mono,
                    fontSize: 11,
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
                      color: color.onAccent,
                      padding: "3px 7px",
                      fontFamily: font.mono,
                      fontSize: 11,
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
                    color: showQueueDetail ? color.onAccent : color.ink,
                    padding: "3px 7px",
                    fontFamily: font.mono,
                    fontSize: 11,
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
                    fontSize: 11,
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
        )}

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
              <div style={{ border: `2.5px solid ${color.ink}`, background: color.white, padding: 6, display: "flex", flexDirection: "column", gap: 4, maxHeight: 160, overflowY: "auto" }}>
                {compatibleAccounts.map((acc) => {
                  const checked = selectedPoolIds.includes(acc.id);
                  const isHealthy = acc.status === "connected";
                  const pTag =
                    acc.provider === "gmail_oauth"
                      ? "OAUTH"
                      : acc.provider === "gmail_smtp"
                        ? "APP PW"
                        : "SMTP";
                  return (
                    <label
                      key={acc.id}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        padding: "4px 6px",
                        background: checked ? color.yellow : "transparent",
                        color: checked ? color.onAccent : color.ink,
                        cursor: "pointer",
                        fontFamily: font.body,
                        fontSize: 12,
                      }}
                    >
                      <span style={{ display: "flex", alignItems: "center", gap: 7, minWidth: 0 }}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => togglePoolAccount(acc.id)}
                        />
                        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          <strong>{acc.label}</strong> ({acc.emailAddress})
                        </span>
                      </span>
                      <span style={{ display: "flex", gap: 3, flexShrink: 0, fontFamily: font.mono, fontSize: 11, fontWeight: 700 }}>
                        <span style={{ border: `1px solid ${color.ink}`, padding: "0 3px", background: color.sand }}>
                          {pTag}
                        </span>
                        {!isHealthy && (
                          <span style={{ border: `1px solid ${color.ink}`, padding: "0 3px", background: color.pink, color: color.onAccent }}>
                            {acc.status.toUpperCase()}
                          </span>
                        )}
                      </span>
                    </label>
                  );
                })}
              </div>
              {selectedPoolIds.some((id) => {
                const a = compatibleAccounts.find((x) => x.id === id);
                return a && a.status !== "connected";
              }) && (
                <div style={{ marginTop: 6 }}>
                  <InlineWarning>
                    One or more selected sender accounts are not connected (paused/disabled/error) and will be skipped during rotation.
                  </InlineWarning>
                </div>
              )}
              {selectedPoolIds.length > 1 && (
                <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60, marginTop: 4 }}>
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

            {(() => {
              const selectedTemplateId = String(data.templateId ?? "");
              const selectedTemplate = selectedTemplateId
                ? templates.find((t) => t.id === selectedTemplateId)
                : undefined;
              const missingTemplate = Boolean(selectedTemplateId && !selectedTemplate);
              const hasSubjectOrBody = Boolean(
                String(data.subject ?? "").trim() ||
                  String(data.bodyText ?? "").trim() ||
                  String(data.bodyHtml ?? "").trim()
              );
              const displaySubject = String(data.subject ?? "") || selectedTemplate?.subject || "";
              const displayBody =
                String(data.bodyText ?? "") ||
                selectedTemplate?.bodyText ||
                (String(data.bodyHtml ?? "") || selectedTemplate?.bodyHtml
                  ? "(HTML email body)"
                  : "");

              return (
                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <label style={{ ...labelStyle, marginBottom: 0 }}>Email Template *</label>
                    <Link
                      to="/automations/templates"
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 3,
                        border: `2px solid ${color.ink}`,
                        background: color.yellow,
                        color: color.onAccent,
                        padding: "2px 7px",
                        fontFamily: font.body,
                        fontSize: 11,
                        fontWeight: 700,
                        textDecoration: "none",
                      }}
                    >
                      <AddIcon sx={{ fontSize: 13 }} />
                      New Template
                    </Link>
                  </div>
                  <select
                    value={selectedTemplate ? selectedTemplate.id : ""}
                    onChange={(e) => {
                      const id = e.target.value;
                      if (!id) {
                        patch({ templateId: "", subject: "", bodyText: "", bodyHtml: "" });
                        return;
                      }
                      const tmpl = templates.find((t) => t.id === id);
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
                    <option value="">
                      {templates.length > 0 ? "Choose an email template…" : "No saved templates yet"}
                    </option>
                    {templates.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name}
                      </option>
                    ))}
                  </select>
                  {missingTemplate && (
                    <InlineWarning>
                      The previously selected template was removed. Choose another template or keep using the saved copy below.
                    </InlineWarning>
                  )}
                  {!selectedTemplate && !missingTemplate && hasSubjectOrBody && (
                    <InlineWarning>
                      This node currently uses an inline email copy (no template linked). Pick a template above to replace it.
                    </InlineWarning>
                  )}
                  {templates.length === 0 && (
                    <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
                      Create a reusable template in{" "}
                      <Link to="/automations/templates">Email Templates</Link> first, then select it here.
                    </div>
                  )}
                  {(selectedTemplate || hasSubjectOrBody) && (
                    <div
                      style={{
                        border: `2px solid ${color.ink}`,
                        background: color.white,
                        padding: "8px 9px",
                        display: "flex",
                        flexDirection: "column",
                        gap: 4,
                      }}
                    >
                      <div style={{ fontFamily: font.mono, fontSize: 11, fontWeight: 700, color: color.ink60, textTransform: "uppercase" }}>
                        Preview (saved copy)
                      </div>
                      <div style={{ fontFamily: font.body, fontSize: 12, fontWeight: 700, color: color.ink, wordBreak: "break-word" }}>
                        {displaySubject || "(No subject)"}
                      </div>
                      {displayBody && (
                        <div
                          style={{
                            fontFamily: font.body,
                            fontSize: 11.5,
                            color: color.ink60,
                            whiteSpace: "pre-line",
                            maxHeight: 90,
                            overflow: "hidden",
                            wordBreak: "break-word",
                          }}
                        >
                          {displayBody.slice(0, 220)}
                          {displayBody.length > 220 ? "…" : ""}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })()}

            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={Boolean(data.replyInThread)}
                  onChange={(e) => patch({ replyInThread: e.target.checked })}
                />
                Reply in same email thread (for follow-ups)
              </label>
              {Boolean(data.replyInThread) && selectedPoolIds.length > 1 && (
                <InlineWarning>
                  With multiple sender accounts in a pool, if the original sender hits its cap or is paused, the follow-up may start a new thread.
                </InlineWarning>
              )}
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
              <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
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
                <div style={{ fontFamily: font.body, fontSize: 11.5, fontWeight: 700, color: testMsg.kind === "ok" ? textColor.green : color.pink }}>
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
                  step="any"
                  value={Number(data.jitterMinMinutes ?? 0)}
                  onChange={(e) => patch({ jitterMinMinutes: Math.max(0, Number(e.target.value) || 0) })}
                  style={inputStyle}
                />
              </div>
              <div>
                <label style={labelStyle}>Jitter Max (mins)</label>
                <input
                  type="number"
                  min={0}
                  step="any"
                  value={Number(data.jitterMaxMinutes ?? 0)}
                  onChange={(e) => patch({ jitterMaxMinutes: Math.max(0, Number(e.target.value) || 0) })}
                  style={inputStyle}
                />
              </div>
            </div>
            {Number(data.jitterMaxMinutes ?? 0) < Number(data.jitterMinMinutes ?? 0) && (
              <InlineWarning>
                Jitter Max must be greater than or equal to Jitter Min.
              </InlineWarning>
            )}
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={Boolean(data.waitForSendWindow)}
                onChange={(e) => patch({ waitForSendWindow: e.target.checked })}
              />
              Clamp wake time into the automation&apos;s send window
            </label>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Shortening duration unblocks waiting leads on the next tick (when send-window clamping is off).
            </div>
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
                <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink60 }}>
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
                          fontSize: 11,
                          fontWeight: 700,
                        }}
                      >
                        {p.label || NODE_META[p.type]?.title || p.type}
                      </span>
                    ))
                  ) : (
                    <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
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
                        color: color.onAccent,
                        padding: "2px 8px",
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 11,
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
                    onChange={(e) => patch({ waitForReplyHours: Math.max(0, Number(e.target.value) || 0) })}
                    style={inputStyle}
                  />
                  <div style={{ fontFamily: font.body, fontSize: 11, color: color.ink60, marginTop: 4 }}>
                    0 checks immediately. Leads wake as soon as a reply arrives (or when the wait expires). Turn off &ldquo;Stop on reply&rdquo; in Settings if you want replied leads to continue down this Condition branch.
                  </div>
                </div>
              )}
            </>
          );
        })()}

        {/* A/B SPLIT */}
        {node.type === "ab_split" && (() => {
          const rawPct = Number(data.variantAPercent ?? 50);
          const pctA = Number.isFinite(rawPct) ? Math.max(1, Math.min(99, Math.round(rawPct))) : 50;
          return (
            <>
              <div>
                <label style={labelStyle}>
                  Variant A Traffic: {pctA}% (Variant B: {100 - pctA}%)
                </label>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <input
                    type="range"
                    min={1}
                    max={99}
                    step={1}
                    value={pctA}
                    onChange={(e) => patch({ variantAPercent: Math.max(1, Math.min(99, Math.round(Number(e.target.value) || 50))) })}
                    style={{ flex: 1 }}
                  />
                  <input
                    type="number"
                    min={1}
                    max={99}
                    step={1}
                    value={pctA}
                    onChange={(e) => patch({ variantAPercent: Math.max(1, Math.min(99, Math.round(Number(e.target.value) || 50))) })}
                    style={{ ...inputStyle, width: 64, textAlign: "center", fontFamily: font.mono }}
                  />
                </div>
              </div>
              <div style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
                Connect <strong>VAR A</strong> and <strong>VAR B</strong> handles to different email nodes to compare reply and bounce rates in Analytics. Each lead stays pinned to its assigned variant on retry.
              </div>
            </>
          );
        })()}

        {/* WEBHOOK */}
        {node.type === "webhook" && (
          <WebhookInspector key={node.id} data={data} patch={patch} />
        )}

        {/* ENRICHMENT, AI & CRM INSPECTORS */}
        {(node.type === "find_website" ||
          node.type === "registry_lookup" ||
          node.type === "xray_lookup" ||
          node.type === "deep_crawl" ||
          node.type === "tech_fingerprint" ||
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

        {node.type === "find_website" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={data.replaceDirectoryUrls !== false}
                onChange={(e) => patch({ replaceDirectoryUrls: e.target.checked })}
              />
              Treat directory/social URLs (Facebook, Yelp, etc.) as missing &amp; search for official site
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={data.useSearchApiFallback !== false}
                onChange={(e) => patch({ useSearchApiFallback: e.target.checked })}
              />
              Fall back to configured Search APIs (Serper / Brave / SerpAPI) if Startpage finds nothing
            </label>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Existing websites returning 403/429/503 or timeouts are kept safe instead of overwritten.
            </div>
          </div>
        )}

        {node.type === "deep_crawl" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <div>
              <label style={labelStyle}>Max Pages per Site (1–50)</label>
              <input
                type="number"
                min={1}
                max={50}
                step={1}
                value={Number(data.maxPages ?? 10)}
                onChange={(e) => {
                  const val = Math.max(1, Math.min(50, Math.round(Number(e.target.value) || 1)));
                  patch({ maxPages: val });
                }}
                style={inputStyle}
              />
            </div>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Skips directory/social URLs and off-site redirects. When &ldquo;Overwrite&rdquo; is off, only newly discovered emails, phones, mobiles, decision makers, and socials are added.
            </div>
          </div>
        )}

        {node.type === "registry_lookup" && (
          <div>
            <label style={labelStyle}>Official Registry</label>
            <select
              value={String(data.registry ?? "auto")}
              onChange={(e) =>
                patch({
                  registry: e.target.value as NonNullable<AutomationNodeData["registry"]>,
                })
              }
              style={inputStyle}
            >
              <option value="auto">Auto-detect by country &amp; category (10 registries)</option>
              <option value="nppes">US NPPES Healthcare (Free, no key)</option>
              <option value="propublica_nonprofit">US Nonprofits / IRS 990 (Free, no key)</option>
              <option value="france_rne">France RNE / Sirene — Dirigeants (Free, no key)</option>
              <option value="norway_brreg">Norway Brreg — Roller (Free, no key)</option>
              <option value="denmark_cvr">Denmark CVR — Owners/Phone/Email (Free, no key)</option>
              <option value="companies_house">UK Companies House (Free API key)</option>
              <option value="nz_nzbn">New Zealand NZBN v5 (Free API key)</option>
              <option value="au_abn">Australia ABR ABN Lookup (Free GUID)</option>
              <option value="gleif">GLEIF Global LEI (Free, no key · entity ID)</option>
              <option value="opencorporates">OpenCorporates (Global, optional key)</option>
            </select>
            <div style={{ marginTop: 6, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Matches active companies by name, skips resigned/protected officers &amp; registered-agent firms. Keys managed in{" "}
              <Link to="/marketing/settings">Enrichment &amp; Keys</Link>.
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
              <label style={labelStyle}>Title Keywords (OR or comma-separated)</label>
              <input
                value={String(data.titles ?? "")}
                onChange={(e) => patch({ titles: e.target.value })}
                placeholder="owner OR founder OR CEO OR president"
                style={inputStyle}
              />
            </div>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Uses public search indexes only (never touches LinkedIn directly). Automatically falls back across configured keys in Auto mode and skips former/non-person hits. Configure keys in{" "}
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
                step={1}
                value={Number(data.maxCandidates ?? 5)}
                onChange={(e) => {
                  const val = Math.max(1, Math.min(7, Math.round(Number(e.target.value) || 1)));
                  patch({ maxCandidates: val });
                }}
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
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Skips free webmail/directory domains (e.g. gmail.com, facebook.com), stops immediately on catch-all domains to save credits, and falls back across configured keys in Auto mode.
            </div>
          </>
        )}

        {node.type === "waterfall_enrich" && (() => {
          const allProviders = ["hunter", "prospeo", "datagma", "findymail"] as const;
          const selectedProviders: string[] = Array.isArray(data.providers)
            ? data.providers.map(String)
            : [...allProviders];
          const toggleProvider = (prov: string) => {
            const next = selectedProviders.includes(prov)
              ? selectedProviders.filter((p) => p !== prov)
              : [...selectedProviders, prov];
            patch({ providers: next });
          };
          return (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5 }}>
                <input
                  type="checkbox"
                  checked={data.onlyIfMissingOrGeneric !== false}
                  onChange={(e) => patch({ onlyIfMissingOrGeneric: e.target.checked })}
                />
                Only run when email is missing or generic (recommended)
              </label>
              <div>
                <label style={labelStyle}>Providers in Cascade</label>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4 }}>
                  {allProviders.map((prov) => (
                    <label
                      key={prov}
                      style={{ display: "flex", alignItems: "center", gap: 6, fontFamily: font.body, fontSize: 12, textTransform: "capitalize" }}
                    >
                      <input
                        type="checkbox"
                        checked={selectedProviders.includes(prov)}
                        onChange={() => toggleProvider(prov)}
                      />
                      {prov}
                    </label>
                  ))}
                </div>
              </div>
              {selectedProviders.length === 0 && (
                <InlineWarning>
                  No waterfall providers selected. This node will skip every lead.
                </InlineWarning>
              )}
              <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
                Skips webmail/directory domains (e.g. gmail.com, facebook.com), saves discovered emails, mobiles &amp; decision makers. Keys configured in{" "}
                <Link to="/settings">App Settings</Link>.
              </div>
            </div>
          );
        })()}

        {node.type === "site_audit" && (
          <>
            <div>
              <label style={labelStyle}>Slow Load Threshold (ms, 500–15000)</label>
              <input
                type="number"
                min={500}
                max={15000}
                step={100}
                value={Number(data.slowThresholdMs ?? 2500)}
                onChange={(e) => {
                  const val = Math.max(500, Math.min(15000, Math.round(Number(e.target.value) || 500)));
                  patch({ slowThresholdMs: val });
                }}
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
              Append audit issues to lead Pain Points (deduped)
            </label>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              403/429/503 WAF blocks, non-HTML responses &amp; directory/social URLs are skipped cleanly instead of creating false issue tags.
            </div>
          </>
        )}

        {node.type === "tech_fingerprint" && (
          <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
            Inspects homepage HTML &amp; response headers for CMS (WordPress, WooCommerce, Shopify, Wix, Squarespace, Webflow, Next.js, Drupal, GoDaddy, Weebly), pixels (GTM, GA, Meta Pixel, Hotjar, Clarity), chat/CRM/booking (HubSpot, Mailchimp, Klaviyo, Calendly, Intercom, Zendesk, Tidio, Crisp), Stripe &amp; infra (Cloudflare, Vercel, Netlify). Skips directory/social URLs and SSRF hosts.
          </div>
        )}

        {node.type === "verify_email_mx" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div>
              <label style={labelStyle}>Inspection Mode</label>
              <select
                value={String(data.mxCheckMode ?? "any_valid")}
                onChange={(e) => patch({ mxCheckMode: e.target.value as "any_valid" | "primary_only" })}
                style={inputStyle}
              >
                <option value="any_valid">Scan all emails (VALID if any domain has MX)</option>
                <option value="primary_only">Primary (first) email only</option>
              </select>
            </div>
            {(data.mxCheckMode ?? "any_valid") === "any_valid" && (
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={data.promoteValidEmail !== false}
                  onChange={(e) => patch({ promoteValidEmail: e.target.checked })}
                />
                Promote first valid email to primary position
              </label>
            )}
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={data.rejectDisposable !== false}
                onChange={(e) => patch({ rejectDisposable: e.target.checked })}
              />
              Reject disposable/throwaway domains (mailinator, etc.)
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={data.failOpenOnTimeout !== false}
                onChange={(e) => patch({ failOpenOnTimeout: e.target.checked })}
              />
              Allow through on transient DNS timeout (avoid false drops)
            </label>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Free DNS check with 10-min TTL caching and RFC 7505 Null-MX (`0 .`) rejection. Works on any existing email domain (including gmail.com).
            </div>
          </div>
        )}

        {node.type === "check_generic_email" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div>
              <label style={labelStyle}>Inspection Mode</label>
              <select
                value={String(data.checkMode ?? "any_personal")}
                onChange={(e) => patch({ checkMode: e.target.value as "any_personal" | "primary_only" })}
                style={inputStyle}
              >
                <option value="any_personal">Scan all emails (branch Personal if any is direct)</option>
                <option value="primary_only">Primary (first) email only</option>
              </select>
            </div>
            {(data.checkMode ?? "any_personal") === "any_personal" && (
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={data.promotePersonalEmail !== false}
                  onChange={(e) => patch({ promotePersonalEmail: e.target.checked })}
                />
                Promote found personal email to primary position
              </label>
            )}
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Missing or malformed emails route to the <strong>GENERIC</strong> branch. Handles +tags, trailing digits (e.g. info2@), and 80+ role prefixes.
            </div>
          </div>
        )}

        {node.type === "clean_data" && (() => {
          const allOff =
            data.stripLegalSuffixes === false &&
            data.titleCaseCity === false &&
            data.normalizeWebsite === false &&
            data.normalizePhones === false &&
            data.normalizeEmails === false;
          return (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
                <input type="checkbox" checked={data.stripLegalSuffixes !== false} onChange={(e) => patch({ stripLegalSuffixes: e.target.checked })} />
                Clean business names (LLC, Inc., | taglines, ALL CAPS)
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
                <input type="checkbox" checked={data.titleCaseCity !== false} onChange={(e) => patch({ titleCaseCity: e.target.checked })} />
                Normalize city casing &amp; punctuation
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
                <input type="checkbox" checked={data.normalizeWebsite !== false} onChange={(e) => patch({ normalizeWebsite: e.target.checked })} />
                Normalize website URLs (strip tracking params, drop junk)
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
                <input type="checkbox" checked={data.normalizePhones !== false} onChange={(e) => patch({ normalizePhones: e.target.checked })} />
                Format phone &amp; mobile numbers (country-aware, dedupe)
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
                <input type="checkbox" checked={data.normalizeEmails !== false} onChange={(e) => patch({ normalizeEmails: e.target.checked })} />
                Clean &amp; deduplicate emails (lowercase, drop junk)
              </label>
              {allOff && (
                <InlineWarning>
                  All cleaning rules are turned off. This node will skip every lead.
                </InlineWarning>
              )}
            </div>
          );
        })()}

        {node.type === "ai_icebreaker" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <div>
                <label style={labelStyle}>Model</label>
                <select
                  value={String(data.model ?? "claude-haiku-4-5-20251001")}
                  onChange={(e) => patch({ model: e.target.value })}
                  style={inputStyle}
                >
                  <option value="claude-haiku-4-5-20251001">Haiku 4.5 (Fast)</option>
                  <option value="claude-sonnet-4-5-20250929">Sonnet 4.5 (Best)</option>
                </select>
              </div>
              <div>
                <label style={labelStyle}>Tone</label>
                <select
                  value={String(data.tone ?? "conversational")}
                  onChange={(e) =>
                    patch({
                      tone: e.target.value as "conversational" | "warm" | "direct" | "consultative",
                    })
                  }
                  style={inputStyle}
                >
                  <option value="conversational">Conversational</option>
                  <option value="warm">Warm &amp; Friendly</option>
                  <option value="direct">Direct</option>
                  <option value="consultative">Consultative</option>
                </select>
              </div>
            </div>
            <div>
              <label style={labelStyle}>Custom Guidance (optional)</label>
              <textarea
                rows={3}
                value={String(data.customInstructions ?? "")}
                onChange={(e) => patch({ customInstructions: e.target.value })}
                placeholder="e.g. Mention their Google reviews or missing booking form. Never mention AI."
                style={{ ...inputStyle, resize: "vertical" }}
              />
            </div>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Uses city, rating, reviews, sentiment, pain points, tech stack, unclaimed status &amp; tags. Anthropic key configured in{" "}
              <Link to="/settings">App Settings</Link>.
            </div>
          </div>
        )}

        {node.type === "ai_qualifier" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div>
              <label style={labelStyle}>Model</label>
              <select
                value={String(data.model ?? "claude-haiku-4-5-20251001")}
                onChange={(e) => patch({ model: e.target.value })}
                style={inputStyle}
              >
                <option value="claude-haiku-4-5-20251001">Haiku 4.5 (Fast)</option>
                <option value="claude-sonnet-4-5-20250929">Sonnet 4.5 (Best)</option>
              </select>
            </div>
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
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={data.applyAiTags !== false}
                onChange={(e) => patch({ applyAiTags: e.target.checked })}
              />
              Apply AI-suggested tags to lead (slugified, max 5)
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={Boolean(data.failOpenOnError)}
                onChange={(e) => patch({ failOpenOnError: e.target.checked })}
              />
              Route to FIT if Anthropic API errors (default: NO FIT)
            </label>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Evaluates name, category, location, rating, reviews, tech stack, sentiment, pain points, tags, unclaimed &amp; contact presence. Key in{" "}
              <Link to="/settings">App Settings</Link>.
            </div>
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
                  <option key={ls.id} value={ls.id} disabled={ls.id === leadSetId}>
                    {ls.name} ({ls.leadsCount} leads){ls.id === leadSetId ? " — source set" : ""}
                  </option>
                ))}
              </select>
            </div>
            {data.targetLeadSetId && String(data.targetLeadSetId) === leadSetId && (
              <InlineWarning>
                Target Lead Set is the same as this automation&apos;s source set — leads will be skipped.
              </InlineWarning>
            )}
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5 }}>
              <input
                type="checkbox"
                checked={Boolean(data.removeFromSource)}
                onChange={(e) => patch({ removeFromSource: e.target.checked })}
              />
              Remove lead from source Lead Set (Move instead of Copy)
            </label>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Deduplicates by both lead ID and identity key. Any active automation watching the target set with auto-enroll enabled will pick up added leads automatically.
            </div>
          </>
        )}

        {node.type === "push_crm" && (
          <>
            <div>
              <label style={labelStyle}>CRM Provider</label>
              <select
                value={
                  String(data.provider ?? "hubspot").toLowerCase() === "ghl"
                    ? "gohighlevel"
                    : String(data.provider ?? "hubspot").toLowerCase()
                }
                onChange={(e) => patch({ provider: e.target.value })}
                style={inputStyle}
              >
                <option value="hubspot">HubSpot</option>
                <option value="gohighlevel">GoHighLevel</option>
                <option value="pipedrive">Pipedrive</option>
              </select>
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5 }}>
              <input
                type="checkbox"
                checked={data.skipIfAlreadySynced !== false}
                onChange={(e) => patch({ skipIfAlreadySynced: e.target.checked })}
              />
              <span>Skip leads already tagged as synced to this CRM</span>
            </label>
            <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60, lineHeight: 1.45 }}>
              Connect credentials under <Link to="/integrations">Integrations</Link>.
              Strips trailing titles from contact names, uses the first email/phone/website from
              multi-value CSV fields, and deduplicates by email before creating.
              {String(data.provider ?? "hubspot").toLowerCase().includes("gohighlevel") ||
              String(data.provider ?? "hubspot").toLowerCase() === "ghl"
                ? " GoHighLevel also forwards your configured locationId if present."
                : ""}
            </div>
          </>
        )}

        {/* STOP / END */}
        {node.type === "stop" && (
          <div
            style={{
              border: `2.5px solid ${color.ink}`,
              background: color.white,
              padding: 10,
              fontFamily: font.body,
              fontSize: 11.5,
              color: color.ink60,
              lineHeight: 1.45,
            }}
          >
            <div style={{ ...labelStyle, marginBottom: 4 }}>Terminal Node</div>
            Leads reaching this node are marked <strong>completed</strong> immediately with their
            next execution cleared. Stop / End nodes cannot have outgoing connections. The Label
            above is recorded in the completion step log.
          </div>
        )}

        {/* UPDATE LEAD */}
        {node.type === "update_lead" && (
          <UpdateLeadInspector key={node.id} data={data} patch={patch} />
        )}

        {/* SCHEDULE / CRON TRIGGER */}
        {node.type === "schedule_trigger" && (
          <ScheduleTriggerInspector
            automationId={automationId}
            nodeId={node.id}
            isPreview={isPreview}
            runtime={runtime}
            data={data}
            leadSets={leadSets}
            patch={patch}
          />
        )}

        {/* SEND WHATSAPP */}
        {node.type === "send_whatsapp" && (
          <SendWhatsAppInspector data={data} patch={patch} />
        )}

        {/* SOCIAL DM / FOLLOW-UP TASK */}
        {node.type === "social_dm" && (
          <SocialDmInspector data={data} patch={patch} />
        )}

        {/* AUTHENTICATED SOCIAL SCRAPERS */}
        {(node.type === "facebook_scraper" ||
          node.type === "instagram_scraper" ||
          node.type === "linkedin_scraper") && (
          <SocialScraperInspector
            platform={
              node.type === "facebook_scraper"
                ? "facebook"
                : node.type === "instagram_scraper"
                  ? "instagram"
                  : "linkedin"
            }
            data={data}
            socialAccounts={socialAccounts}
            patch={patch}
          />
        )}

        {/* GOOGLE SHEETS / AIRTABLE APPEND ROW */}
        {node.type === "sheets_append" && (
          <SheetsAppendInspector data={data} patch={patch} />
        )}

        {/* LEAD SCORE / MATH OPERATION */}
        {node.type === "lead_score_op" && (
          <LeadScoreOpInspector data={data} patch={patch} />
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
                    <span style={{ marginLeft: 5, fontFamily: font.mono, fontSize: 11, fontWeight: 700, color: color.ink60 }}>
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
                    <span style={{ marginLeft: 5, fontFamily: font.mono, fontSize: 11, fontWeight: 700, color: color.ink60 }}>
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
