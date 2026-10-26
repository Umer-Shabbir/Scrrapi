import "@xyflow/react/dist/style.css";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  addEdge,
  Background,
  BackgroundVariant,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  getBezierPath,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Connection,
  type Edge,
  type EdgeProps,
  type Node,
} from "@xyflow/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import AutoFixHighIcon from "@mui/icons-material/AutoFixHigh";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import PauseIcon from "@mui/icons-material/Pause";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import RedoIcon from "@mui/icons-material/Redo";
import RefreshIcon from "@mui/icons-material/Refresh";
import SaveIcon from "@mui/icons-material/Save";
import ScienceIcon from "@mui/icons-material/Science";
import StopIcon from "@mui/icons-material/Stop";
import UndoIcon from "@mui/icons-material/Undo";
import CloseIcon from "@mui/icons-material/Close";
import { api } from "../../api/client";
import { marketingApi } from "../../api/marketing";
import type {
  AutomationGraph,
  AutomationGraphEdge,
  AutomationGraphNode,
  AutomationNodeData,
  AutomationNodeType,
  GraphValidationResult,
  LeadSetsResponse,
  SendWindow,
  SimulationResponse,
} from "../../types";
import { color, font, scrim, textColor } from "../../theme/neobrutalist";
import { automationNodeTypes, DEFAULT_BATCH_BY_TYPE, type RenderNodeData } from "../../components/marketing/AutomationNodes";
import { getRulesForParents } from "../../components/marketing/conditionCatalog";
import NodeInspector from "../../components/marketing/NodeInspector";
import NodePalette from "../../components/marketing/NodePalette";
import RunsTab from "../../components/marketing/RunsTab";
import SettingsTab from "../../components/marketing/SettingsTab";
import TasksListView from "../../components/marketing/TasksListView";
import NeoButton from "../../components/neo/NeoButton";
import { SkeletonCard } from "../../components/neo/Skeleton";

const DEFAULT_SEND_WINDOW: SendWindow = {
  enabled: false,
  days: [0, 1, 2, 3, 4],
  startHour: "09:00",
  endHour: "17:00",
};

function defaultDataForType(type: AutomationNodeType): AutomationNodeData {
  switch (type) {
    case "start":
      return { label: "Lead Set Trigger" };
    case "schedule_trigger":
      return {
        label: "Schedule Trigger",
        cronExpression: "0 9 * * 1",
        timezone: "",
        filterRule: "all",
        filterValue: "",
        batchLimit: 500,
        allowReenroll: true,
        runOnActivate: false,
      };
    case "send_whatsapp":
      return {
        label: "Send WhatsApp",
        provider: "auto",
        messageMode: "text",
        bodyText: "",
        templateLang: "en_US",
        fallbackMobile: true,
        fallbackPhone: true,
      };
    case "social_dm":
      return {
        label: "Social DM / Task",
        dmMode: "api_with_task_fallback",
        platform: "auto",
        provider: "auto",
        taskTitle: "DM {{name}}",
        messageText: "",
        dueInDays: 1,
        skipIfNoProfileUrl: true,
      };
    case "sheets_append":
      return {
        label: "Sheets / Airtable",
        provider: "google_sheets",
        spreadsheetId: "",
        sheetTab: "Sheet1",
        airtableBaseId: "",
        airtableTableName: "",
        dedupeByField: "none",
        updateOnDuplicate: false,
        createHeadersIfEmpty: true,
      };
    case "lead_score_op":
      return {
        label: "Lead Score Op",
        operation: "add",
        points: 10,
        reason: "",
        dedupePerNode: true,
      };
    case "send_gmail":
      return { label: "Send Gmail", subject: "", bodyText: "", bodyHtml: "", replyInThread: false };
    case "facebook_scraper":
      return {
        label: "Facebook Scraper",
        socialAccountIds: [],
        autoBackfillContacts: true,
        overwrite: false,
        skipIfScrapedWithinDays: 30,
        extractPosts: false,
        onSessionError: "pause_wait",
      };
    case "instagram_scraper":
      return {
        label: "Instagram Scraper",
        socialAccountIds: [],
        autoBackfillContacts: true,
        overwrite: false,
        skipIfScrapedWithinDays: 30,
        extractPosts: false,
        onSessionError: "pause_wait",
      };
    case "linkedin_scraper":
      return {
        label: "LinkedIn Scraper",
        socialAccountIds: [],
        autoBackfillContacts: true,
        overwrite: false,
        skipIfScrapedWithinDays: 30,
        extractPosts: false,
        onSessionError: "pause_wait",
      };
    case "send_smtp":
      return { label: "Send SMTP", subject: "", bodyText: "", bodyHtml: "", replyInThread: false };
    case "delay":
      return { label: "Wait", amount: 2, unit: "days", jitterMinMinutes: 0, jitterMaxMinutes: 0, waitForSendWindow: true };
    case "condition":
      return { label: "If Replied?", ruleType: "has_replied", waitForReplyHours: 0 };
    case "ab_split":
      return { label: "A/B Split", variantAPercent: 50 };
    case "webhook":
      return {
        label: "Webhook",
        url: "",
        method: "POST",
        headersJson: "",
        bodyJson: "",
        timeoutSeconds: 12,
        overwrite: true,
      };
    case "find_website":
      return {
        label: "Find Website",
        overwrite: false,
        replaceDirectoryUrls: true,
        useSearchApiFallback: true,
      };
    case "deep_crawl":
      return { label: "Deep Site Crawl", maxPages: 10, overwrite: false };
    case "registry_lookup":
      return { label: "Registry Lookup", registry: "auto", overwrite: false };
    case "xray_lookup":
      return { label: "X-Ray LinkedIn", provider: "auto", titles: "", overwrite: false };
    case "pattern_verify":
      return { label: "Pattern + Verify", provider: "auto", maxCandidates: 5, onlyIfMissingOrGeneric: true, acceptCatchAll: false };
    case "waterfall_enrich":
      return { label: "Waterfall API", onlyIfMissingOrGeneric: true };
    case "check_generic_email":
      return { label: "Generic Email?", checkMode: "any_personal", promotePersonalEmail: true };
    case "verify_email_mx":
      return {
        label: "Verify MX",
        mxCheckMode: "any_valid",
        promoteValidEmail: true,
        rejectDisposable: true,
        failOpenOnTimeout: true,
      };
    case "tech_fingerprint":
      return { label: "Tech Stack", overwrite: false };
    case "site_audit":
      return { label: "Site Audit", slowThresholdMs: 2500, addIssueTags: true, appendIssuesToPainPoints: false };
    case "clean_data":
      return {
        label: "Clean Data",
        stripLegalSuffixes: true,
        titleCaseCity: true,
        normalizeWebsite: true,
        normalizePhones: true,
        normalizeEmails: true,
      };
    case "ai_icebreaker":
      return {
        label: "AI Icebreaker",
        overwrite: false,
        model: "claude-haiku-4-5-20251001",
        tone: "conversational",
        customInstructions: "",
      };
    case "ai_qualifier":
      return {
        label: "AI Qualifier",
        criteria: "",
        model: "claude-haiku-4-5-20251001",
        applyAiTags: true,
        failOpenOnError: false,
      };
    case "move_to_lead_set":
      return { label: "Move to Set", targetLeadSetId: "", removeFromSource: false };
    case "push_crm":
      return { label: "Push to CRM", provider: "hubspot", skipIfAlreadySynced: true };
    case "update_lead":
      return { label: "Update Lead", setStatus: "", addTags: [], removeTags: [], setSuppressed: null };
    case "stop":
      return { label: "End Sequence" };
  }
}

interface DisconnectEdgeData extends Record<string, unknown> {
  label?: string;
  stroke?: string;
  hasQueue?: boolean;
  onDelete?: (edgeId: string) => void;
}

function DisconnectableEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  selected,
  data,
}: EdgeProps<Edge<DisconnectEdgeData>>) {
  const [hovered, setHovered] = useState(false);
  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  const baseStroke = data?.stroke ?? color.ink;
  const active = hovered || Boolean(selected);
  const stroke = active ? color.pink : baseStroke;
  const edgeLabel = typeof data?.label === "string" ? data.label : "";
  const hasQueue = Boolean(data?.hasQueue);

  return (
    <g
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onDoubleClick={(e) => {
        e.stopPropagation();
        data?.onDelete?.(id);
      }}
    >
      <title>Double-click to disconnect</title>
      {/* Wide invisible hit target so individual overlapping edges are easy to hover/select */}
      <path
        d={edgePath}
        fill="none"
        stroke="transparent"
        strokeWidth={22}
        className="react-flow__edge-interaction"
        style={{ cursor: "pointer" }}
      />
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          stroke,
          strokeWidth: active ? 4 : 3,
          ...(hasQueue ? { strokeDasharray: "6 4" } : {}),
        }}
      />
      {(edgeLabel || active) && (
        <EdgeLabelRenderer>
          <div
            onMouseEnter={() => setHovered(true)}
            onMouseLeave={() => setHovered(false)}
            onDoubleClick={(e) => {
              e.stopPropagation();
              data?.onDelete?.(id);
            }}
            title="Double-click to disconnect"
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              pointerEvents: "all",
              display: "inline-flex",
              alignItems: "center",
              gap: 4,
              zIndex: active ? 20 : 1,
            }}
            className="nodrag nopan"
          >
            {edgeLabel && (
              <span
                style={{
                  background: hasQueue ? color.yellow : color.bg,
                  border: `${hasQueue ? 2 : 1.5}px solid ${active ? color.pink : color.ink}`,
                  padding: "1px 5px",
                  fontFamily: font.mono,
                  fontWeight: 700,
                  fontSize: 11,
                  lineHeight: "14px",
                  color: hasQueue ? color.onAccent : active ? color.ink : baseStroke,
                  whiteSpace: "nowrap",
                }}
              >
                {edgeLabel}
              </span>
            )}
            {active && data?.onDelete && (
              <button
                type="button"
                title="Disconnect this connection"
                aria-label="Disconnect this connection"
                onClick={(e) => {
                  e.stopPropagation();
                  data.onDelete?.(id);
                }}
                style={{
                  width: 24,
                  height: 24,
                  padding: 0,
                  display: "inline-grid",
                  placeItems: "center",
                  background: color.pink,
                  color: color.onAccent,
                  border: `2px solid ${color.ink}`,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  lineHeight: 1,
                  cursor: "pointer",
                  boxShadow: `2px 2px 0px ${color.ink}`,
                }}
              >
                ✕
              </button>
            )}
          </div>
        </EdgeLabelRenderer>
      )}
    </g>
  );
}

const automationEdgeTypes = {
  disconnectable: DisconnectableEdge,
};

function handleDisplayLabel(handle?: string | null): string | undefined {
  if (!handle) return undefined;
  switch (handle) {
    case "true": return "TRUE";
    case "false": return "FALSE";
    case "a": return "VAR A";
    case "b": return "VAR B";
    case "generic": return "GENERIC";
    case "personal": return "PERSONAL";
    case "valid": return "VALID";
    case "invalid": return "INVALID";
    case "qualified": return "FIT";
    case "disqualified": return "NO FIT";
    default: return handle.toUpperCase();
  }
}

function toFlowEdge(edge: AutomationGraphEdge): Edge {
  const handle = edge.sourceHandle ?? undefined;
  const stroke =
    handle === "true"
      ? "var(--text-green)"
      : handle === "false"
        ? "var(--text-pink)"
        : handle === "a"
          ? color.blue
          : handle === "b"
            ? color.orange
            : color.ink;
  const lbl = handleDisplayLabel(handle) ?? edge.label;
  return {
    id: edge.id,
    type: "disconnectable",
    source: edge.source,
    target: edge.target,
    sourceHandle: handle,
    targetHandle: edge.targetHandle ?? undefined,
    label: lbl,
    animated: false,
    style: { stroke, strokeWidth: 3 },
    data: { stroke, label: typeof lbl === "string" ? lbl : undefined },
  };
}

function stripRuntimeData(data: Record<string, unknown>): AutomationNodeData {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(data)) {
    if (!k.startsWith("_")) out[k] = v;
  }
  return out as AutomationNodeData;
}

function EditorInner() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const rf = useReactFlow();
  const wrapperRef = useRef<HTMLDivElement | null>(null);

  const [tab, setTab] = useState<"canvas" | "runs" | "tasks" | "settings">("canvas");
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [previewNode, setPreviewNode] = useState<AutomationGraphNode | null>(null);
  const [initialized, setInitialized] = useState(false);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [leadSetId, setLeadSetId] = useState<string | null>(null);
  const [autoEnrollNewLeads, setAutoEnrollNewLeads] = useState(true);
  const [scheduleCron, setScheduleCron] = useState("");
  const [timezone, setTimezone] = useState("UTC");
  const [sendWindow, setSendWindow] = useState<SendWindow>(DEFAULT_SEND_WINDOW);
  const [stopOnReply, setStopOnReply] = useState(true);
  const [stopOnBounce, setStopOnBounce] = useState(true);
  const [respectSuppression, setRespectSuppression] = useState(true);
  const [verifyMxBeforeSend, setVerifyMxBeforeSend] = useState(false);
  const [includeUnsubscribeFooter, setIncludeUnsubscribeFooter] = useState(false);
  const [bouncePauseThresholdPct, setBouncePauseThresholdPct] = useState(8);

  const [simOpen, setSimOpen] = useState(false);
  const [simLeadId, setSimLeadId] = useState("");
  const [simReplied, setSimReplied] = useState(false);
  const [simVariant, setSimVariant] = useState<"a" | "b">("a");
  const [simResult, setSimResult] = useState<SimulationResponse | null>(null);

  const [dirty, setDirty] = useState(false);
  const [validation, setValidation] = useState<GraphValidationResult | null>(null);
  const [banner, setBanner] = useState<{ kind: "ok" | "err" | "warn"; text: string } | null>(null);

  // Simple undo/redo snapshot stacks for node/edge edits
  const [past, setPast] = useState<{ nodes: Node[]; edges: Edge[] }[]>([]);
  const [future, setFuture] = useState<{ nodes: Node[]; edges: Edge[] }[]>([]);

  const pushHistory = useCallback(() => {
    setPast((p) => [...p.slice(-24), { nodes, edges }]);
    setFuture([]);
    setDirty(true);
  }, [nodes, edges]);

  const { data: automation, isLoading } = useQuery({
    queryKey: ["marketing-automation", id],
    queryFn: () => marketingApi.getAutomation(id!),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      if (tab === "runs") return 10_000;
      const st = query.state.data?.status;
      return st === "active" ? 5_000 : false;
    },
  });

  const { data: accountsData } = useQuery({
    queryKey: ["marketing-accounts"],
    queryFn: marketingApi.listAccounts,
  });
  const { data: socialAccountsData } = useQuery({
    queryKey: ["marketing-social-accounts"],
    queryFn: () => marketingApi.listSocialAccounts(),
  });
  const { data: templatesData } = useQuery({
    queryKey: ["marketing-templates"],
    queryFn: marketingApi.listTemplates,
  });
  const { data: leadSetsData } = useQuery({
    queryKey: ["lead-sets"],
    queryFn: () => api.get<LeadSetsResponse>("/api/lead-sets/"),
  });
  const { data: sampleLeadsData } = useQuery({
    queryKey: ["marketing-sample-leads", id, leadSetId],
    queryFn: () => marketingApi.getSampleLeads(id!),
    enabled: Boolean(id),
  });

  const accounts = useMemo(() => accountsData?.items ?? [], [accountsData]);
  const socialAccounts = useMemo(() => socialAccountsData?.items ?? [], [socialAccountsData]);
  const templates = useMemo(() => templatesData?.items ?? [], [templatesData]);
  const leadSets = useMemo(() => leadSetsData?.items ?? [], [leadSetsData]);

  useEffect(() => {
    if (!automation || initialized) return;
    setName(automation.name);
    setDescription(automation.description ?? "");
    setLeadSetId(automation.leadSetId);
    setAutoEnrollNewLeads(automation.autoEnrollNewLeads);
    setScheduleCron(automation.scheduleCron ?? "");
    setTimezone(automation.timezone || "UTC");
    setSendWindow(automation.sendWindow ?? DEFAULT_SEND_WINDOW);
    setStopOnReply(automation.stopOnReply);
    setStopOnBounce(automation.stopOnBounce);
    setRespectSuppression(automation.respectSuppression);
    setVerifyMxBeforeSend(automation.verifyMxBeforeSend ?? false);
    setIncludeUnsubscribeFooter(automation.includeUnsubscribeFooter ?? false);
    setBouncePauseThresholdPct(automation.bouncePauseThresholdPct ?? 8);
    setValidation(automation.validation ?? null);

    const g = automation.graph ?? { nodes: [], edges: [] };
    setNodes(
      g.nodes.map((n) => ({
        id: n.id,
        type: n.type,
        position: n.position,
        data: n.data as Record<string, unknown>,
      })),
    );
    setEdges(g.edges.map(toFlowEdge));
    setInitialized(true);
  }, [automation, initialized, setNodes, setEdges]);

  const errorNodeIds = useMemo(() => {
    const s = new Set<string>();
    for (const err of validation?.errors ?? []) {
      if (err.nodeId) s.add(err.nodeId);
    }
    return s;
  }, [validation]);

  const displayNodes: Node[] = useMemo(() => {
    const accMap = new Map(accounts.map((a) => [a.id, a.label]));
    const socAccMap = new Map(socialAccounts.map((a) => [a.id, a.label]));
    const lsMap = new Map(leadSets.map((l) => [l.id, l.name]));
    const lsObj = leadSets.find((l) => l.id === leadSetId);
    const nodeCounts = automation?.stats?.nodeCounts ?? {};
    const nodeRuntime = automation?.nodeRuntime ?? {};
    return nodes.map((n) => {
      const base = n.data as RenderNodeData;
      const isSocialScraper =
        n.type === "facebook_scraper" ||
        n.type === "instagram_scraper" ||
        n.type === "linkedin_scraper";
      return {
        ...n,
        data: {
          ...base,
          _count: nodeCounts[n.id] ?? 0,
          _hasError: errorNodeIds.has(n.id),
          _runtime: nodeRuntime[n.id],
          _accountLabel: (() => {
            if (isSocialScraper) {
              const firstSocId =
                Array.isArray(base.socialAccountIds) && base.socialAccountIds.length > 0
                  ? String(base.socialAccountIds[0])
                  : "";
              return firstSocId ? socAccMap.get(firstSocId) : undefined;
            }
            const firstId =
              Array.isArray(base.accountIds) && base.accountIds.length > 0
                ? String(base.accountIds[0])
                : base.accountId
                  ? String(base.accountId)
                  : "";
            return firstId ? accMap.get(firstId) : undefined;
          })(),
          _leadSetLabel: lsObj ? `${lsObj.name} (${lsObj.leadsCount} leads)` : undefined,
          _targetSetLabel: base.targetLeadSetId ? lsMap.get(String(base.targetLeadSetId)) : undefined,
        },
      };
    });
  }, [nodes, accounts, socialAccounts, leadSets, leadSetId, automation?.stats?.nodeCounts, automation?.nodeRuntime, errorNodeIds]);

  const deleteEdge = useCallback(
    (edgeId: string) => {
      pushHistory();
      setEdges((eds) => eds.filter((e) => e.id !== edgeId));
    },
    [pushHistory, setEdges],
  );

  const displayEdges: Edge[] = useMemo(() => {
    const edgeQueues = automation?.edgeQueues ?? {};
    return edges.map((e) => {
      const q = edgeQueues[e.id];
      const baseData = (e.data as DisconnectEdgeData | undefined) ?? {};
      const baseLabel = typeof e.label === "string" ? e.label : baseData.label ?? "";
      if (!q || q.count <= 0) {
        return {
          ...e,
          type: "disconnectable",
          animated: false,
          data: {
            ...baseData,
            label: baseLabel || undefined,
            hasQueue: false,
            onDelete: deleteEdge,
          },
        };
      }
      const queueLabel = `${baseLabel ? `${baseLabel} · ` : ""}${q.count} (${q.batches}b)`;
      return {
        ...e,
        type: "disconnectable",
        animated: true,
        data: {
          ...baseData,
          label: queueLabel,
          hasQueue: true,
          onDelete: deleteEdge,
        },
      };
    });
  }, [edges, automation?.edgeQueues, deleteEdge]);

  const buildGraphPayload = useCallback((): AutomationGraph => {
    return {
      nodes: nodes.map((n) => ({
        id: n.id,
        type: n.type as AutomationNodeType,
        position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
        data: stripRuntimeData(n.data as Record<string, unknown>),
      })),
      edges: edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        sourceHandle: e.sourceHandle ?? null,
        targetHandle: e.targetHandle ?? null,
      })),
      viewport: rf.getViewport(),
    };
  }, [nodes, edges, rf]);

  const saveMutation = useMutation({
    mutationFn: () =>
      marketingApi.updateAutomation(id!, {
        name: name.trim() || "Untitled Automation",
        description: description.trim() || undefined,
        leadSetId,
        autoEnrollNewLeads,
        scheduleCron: scheduleCron.trim() || null,
        timezone: timezone.trim() || "UTC",
        sendWindow,
        stopOnReply,
        stopOnBounce,
        respectSuppression,
        verifyMxBeforeSend,
        includeUnsubscribeFooter,
        bouncePauseThresholdPct,
        graph: buildGraphPayload(),
      }),
    onSuccess: (updated) => {
      setDirty(false);
      setValidation(updated.validation ?? null);
      qc.setQueryData(["marketing-automation", id], updated);
      qc.invalidateQueries({ queryKey: ["marketing-automations"] });
      setBanner({
        kind: updated.validation?.valid ? "ok" : "warn",
        text: updated.validation?.valid
          ? "Saved workflow — ready to run."
          : `Saved draft (${updated.validation?.errors.length ?? 0} issue(s) to fix before starting).`,
      });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const lifecycleMutation = useMutation({
    mutationFn: async (action: "start" | "pause" | "resume" | "stop" | "run") => {
      if (dirty) {
        await saveMutation.mutateAsync();
      }
      if (action === "start") return marketingApi.startAutomation(id!);
      if (action === "pause") return marketingApi.pauseAutomation(id!);
      if (action === "resume") return marketingApi.resumeAutomation(id!);
      if (action === "stop") return marketingApi.stopAutomation(id!);
      return marketingApi.runAutomationNow(id!);
    },
    onSuccess: (_res, action) => {
      qc.invalidateQueries({ queryKey: ["marketing-automation", id] });
      qc.invalidateQueries({ queryKey: ["marketing-automations"] });
      qc.invalidateQueries({ queryKey: ["marketing-enrollments", id] });
      if (action === "start") setBanner({ kind: "ok", text: "Automation started and enrolling leads." });
      if (action === "pause") setBanner({ kind: "warn", text: "Automation paused." });
      if (action === "resume") setBanner({ kind: "ok", text: "Automation resumed." });
      if (action === "stop") setBanner({ kind: "err", text: "Automation stopped." });
      if (action === "run") setBanner({ kind: "ok", text: "Synced Lead Set and queued execution tick." });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const validateMutation = useMutation({
    mutationFn: async () => {
      if (dirty) await saveMutation.mutateAsync();
      return marketingApi.validateAutomation(id!);
    },
    onSuccess: (res) => {
      setValidation(res);
      setBanner(
        res.valid
          ? { kind: "ok", text: res.warnings.length ? `Valid with ${res.warnings.length} warning(s).` : "Workflow is valid and ready to run!" }
          : { kind: "err", text: `${res.errors.length} error(s): ${res.errors[0].message}` },
      );
    },
  });

  const simMutation = useMutation({
    mutationFn: async () => {
      if (dirty) await saveMutation.mutateAsync();
      return marketingApi.simulateAutomation(id!, {
        resultId: simLeadId || null,
        simulateReplied: simReplied,
        simulateAbVariant: simVariant,
      });
    },
    onSuccess: (res) => setSimResult(res),
  });

  const selectedIncomingEdges = useMemo(() => {
    if (!selectedNodeId) return [];
    const nodeMap = new Map(nodes.map((n) => [n.id, n]));
    return edges
      .filter((e) => e.target === selectedNodeId)
      .map((e) => {
        const src = nodeMap.get(e.source);
        return {
          id: e.id,
          nodeId: e.source,
          nodeLabel: String((src?.data as AutomationNodeData | undefined)?.label || src?.type || e.source),
          handleLabel: handleDisplayLabel(e.sourceHandle),
        };
      });
  }, [selectedNodeId, edges, nodes]);

  const selectedOutgoingEdges = useMemo(() => {
    if (!selectedNodeId) return [];
    const nodeMap = new Map(nodes.map((n) => [n.id, n]));
    return edges
      .filter((e) => e.source === selectedNodeId)
      .map((e) => {
        const tgt = nodeMap.get(e.target);
        return {
          id: e.id,
          nodeId: e.target,
          nodeLabel: String((tgt?.data as AutomationNodeData | undefined)?.label || tgt?.type || e.target),
          handleLabel: handleDisplayLabel(e.sourceHandle),
        };
      });
  }, [selectedNodeId, edges, nodes]);

  const selectedParentNodes = useMemo(() => {
    if (!selectedNodeId) return [];
    const incomingIds = edges
      .filter((e) => e.target === selectedNodeId)
      .map((e) => e.source);
    return Array.from(new Set(incomingIds))
      .map((pid) => nodes.find((n) => n.id === pid))
      .filter((n): n is Node => Boolean(n))
      .map((n) => ({
        id: n.id,
        type: n.type as AutomationNodeType,
        label: String((n.data as AutomationNodeData)?.label || n.type),
      }));
  }, [selectedNodeId, edges, nodes]);

  const onConnect = useCallback(
    (conn: Connection) => {
      pushHistory();
      const handle = conn.sourceHandle ?? null;
      const newEdge: AutomationGraphEdge = {
        id: `e-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        source: conn.source!,
        target: conn.target!,
        sourceHandle: handle,
        targetHandle: conn.targetHandle ?? null,
      };
      setEdges((eds) => addEdge(toFlowEdge(newEdge), eds));
      // Smart default: when wiring a source into a fresh Condition node,
      // auto-select the most relevant rule for that parent node type.
      const srcNode = nodes.find((n) => n.id === conn.source);
      const tgtNode = nodes.find((n) => n.id === conn.target);
      if (srcNode && tgtNode && tgtNode.type === "condition") {
        const defaultRules = getRulesForParents([srcNode.type as AutomationNodeType], false);
        const existingRule = (tgtNode.data as AutomationNodeData)?.ruleType;
        if (!existingRule || !defaultRules.includes(existingRule)) {
          setNodes((nds) =>
            nds.map((n) =>
              n.id === tgtNode.id
                ? { ...n, data: { ...n.data, ruleType: defaultRules[0] } }
                : n,
            ),
          );
        }
      }
    },
    [pushHistory, setEdges, nodes, setNodes],
  );

  const openPreviewNode = useCallback((type: AutomationNodeType) => {
    setSelectedNodeId(null);
    setPreviewNode({
      id: `__preview__-${type}`,
      type,
      position: { x: 0, y: 0 },
      data: {
        ...(type === "start" || type === "schedule_trigger" ? {} : DEFAULT_BATCH_BY_TYPE[type]),
        ...defaultDataForType(type),
      },
    });
  }, []);

  const addNodeAt = useCallback(
    (type: AutomationNodeType, position?: { x: number; y: number }, dataOverride?: AutomationNodeData) => {
      pushHistory();
      const newId = `${type}-${Date.now().toString(36)}`;
      const fallbackPos = { x: 280 + (nodes.length % 3) * 40, y: 120 + nodes.length * 110 };
      setNodes((nds) => [
        ...nds,
        {
          id: newId,
          type,
          position: position ?? fallbackPos,
          data: dataOverride
            ? { ...dataOverride }
            : {
                ...(type === "start" || type === "schedule_trigger" ? {} : DEFAULT_BATCH_BY_TYPE[type]),
                ...defaultDataForType(type),
              },
        },
      ]);
      setPreviewNode(null);
      setSelectedNodeId(newId);
    },
    [nodes.length, pushHistory, setNodes],
  );

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      const type = e.dataTransfer.getData("application/marketing-node") as AutomationNodeType;
      if (!type) return;
      const pos = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      addNodeAt(type, pos);
    },
    [rf, addNodeAt],
  );

  const updateNodeData = useCallback(
    (nodeId: string, patch: Partial<AutomationNodeData>) => {
      if (nodeId.startsWith("__preview__-")) {
        setPreviewNode((prev) =>
          prev && prev.id === nodeId ? { ...prev, data: { ...prev.data, ...patch } } : prev,
        );
        return;
      }
      setDirty(true);
      setNodes((nds) =>
        nds.map((n) => (n.id === nodeId ? { ...n, data: { ...n.data, ...patch } } : n)),
      );
    },
    [setNodes],
  );

  const deleteNode = useCallback(
    (nodeId: string) => {
      pushHistory();
      setNodes((nds) => nds.filter((n) => n.id !== nodeId));
      setEdges((eds) => eds.filter((e) => e.source !== nodeId && e.target !== nodeId));
      if (selectedNodeId === nodeId) setSelectedNodeId(null);
    },
    [pushHistory, selectedNodeId, setNodes, setEdges],
  );

  const autoLayout = () => {
    pushHistory();
    const start = nodes.find((n) => n.type === "start");
    if (!start) return;
    const outgoing = new Map<string, Edge[]>();
    for (const e of edges) {
      const list = outgoing.get(e.source) ?? [];
      list.push(e);
      outgoing.set(e.source, list);
    }
    const levelMap = new Map<string, number>();
    const queue: string[] = [start.id];
    levelMap.set(start.id, 0);
    while (queue.length) {
      const curr = queue.shift()!;
      const lvl = levelMap.get(curr)!;
      for (const e of outgoing.get(curr) ?? []) {
        if (!levelMap.has(e.target)) {
          levelMap.set(e.target, lvl + 1);
          queue.push(e.target);
        }
      }
    }
    const byLevel = new Map<number, Node[]>();
    for (const n of nodes) {
      const lvl = levelMap.get(n.id) ?? 0;
      const arr = byLevel.get(lvl) ?? [];
      arr.push(n);
      byLevel.set(lvl, arr);
    }
    setNodes((nds) =>
      nds.map((n) => {
        const lvl = levelMap.get(n.id) ?? 0;
        const siblings = byLevel.get(lvl) ?? [n];
        const idx = siblings.findIndex((s) => s.id === n.id);
        const totalWidth = (siblings.length - 1) * 290;
        return {
          ...n,
          position: { x: 300 + idx * 290 - totalWidth / 2, y: 60 + lvl * 175 },
        };
      }),
    );
    requestAnimationFrame(() => rf.fitView({ padding: 0.2 }));
  };

  const undo = () => {
    if (!past.length) return;
    const prev = past[past.length - 1];
    setFuture((f) => [{ nodes, edges }, ...f.slice(0, 24)]);
    setPast((p) => p.slice(0, -1));
    setNodes(prev.nodes);
    setEdges(prev.edges);
    setDirty(true);
  };

  const redo = () => {
    if (!future.length) return;
    const next = future[0];
    setPast((p) => [...p.slice(-24), { nodes, edges }]);
    setFuture((f) => f.slice(1));
    setNodes(next.nodes);
    setEdges(next.edges);
    setDirty(true);
  };

  const selectedNode: AutomationGraphNode | null = useMemo(() => {
    if (!selectedNodeId) return null;
    const found = nodes.find((n) => n.id === selectedNodeId);
    if (!found) return null;
    return {
      id: found.id,
      type: found.type as AutomationNodeType,
      position: found.position,
      data: stripRuntimeData(found.data as Record<string, unknown>),
    };
  }, [nodes, selectedNodeId]);

  if (isLoading || !automation) {
    return (
      <div style={{ padding: 32 }}>
        <SkeletonCard height={48} />
        <div style={{ marginTop: 16 }}>
          <SkeletonCard height={480} />
        </div>
      </div>
    );
  }

  const statusColor =
    automation.status === "active"
      ? textColor.green
      : automation.status === "paused"
        ? textColor.orange
        : automation.status === "stopped"
          ? textColor.pink
          : automation.status === "completed"
            ? textColor.blue
            : color.ink60;

  const tbBtn = (opts?: {
    active?: boolean;
    variant?: "default" | "primary" | "destructive" | "dirty";
    iconOnly?: boolean;
    disabled?: boolean;
  }): React.CSSProperties => {
    const v = opts?.variant ?? "default";
    const bg =
      v === "primary"
        ? color.blue
        : v === "destructive"
          ? color.pink
          : v === "dirty"
            ? color.yellow
            : opts?.active
              ? color.yellow
              : color.white;
    const fg = color.ink;
    return {
      height: 26,
      width: opts?.iconOnly ? 26 : undefined,
      padding: opts?.iconOnly ? 0 : "0 8px",
      display: "inline-flex",
      alignItems: "center",
      justifyContent: "center",
      gap: 4,
      border: `2px solid ${color.ink}`,
      background: bg,
      color: fg,
      fontFamily: font.body,
      fontWeight: 700,
      fontSize: 11,
      letterSpacing: "0.3px",
      textTransform: "uppercase",
      cursor: opts?.disabled ? "default" : "pointer",
      opacity: opts?.disabled ? 0.4 : 1,
      whiteSpace: "nowrap",
      flexShrink: 0,
      boxSizing: "border-box",
    };
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "calc(100vh - 64px)", background: color.bg }}>
      {/* Single-row Compact Editor Toolbar */}
      <div
        style={{
          height: 46,
          background: `linear-gradient(${color.ink}, ${color.ink}) bottom / 100% 3px no-repeat, ${color.white}`,
          padding: "0 12px",
          display: "grid",
          gridTemplateColumns: "1fr auto 1fr",
          alignItems: "center",
          gap: 10,
          flexShrink: 0,
          overflowX: "auto",
          boxSizing: "border-box",
        }}
      >
        {/* Left: back + name + status tag */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, justifySelf: "start", maxWidth: "100%" }}>
          <button
            type="button"
            onClick={() => navigate("/automations")}
            title="Back to Automations"
            aria-label="Back to Automations"
            style={tbBtn({ iconOnly: true })}
          >
            <ArrowBackIcon sx={{ fontSize: 14 }} />
          </button>
          <div style={{ display: "flex", alignItems: "center", gap: 4, minWidth: 0, flex: "0 1 auto" }}>
            <div
              style={{
                position: "relative",
                display: "inline-flex",
                alignItems: "center",
                height: 26,
                minWidth: 0,
                maxWidth: 260,
                flex: "0 1 auto",
                overflow: "hidden",
                fontFamily: font.head,
                fontSize: 14,
                fontWeight: 400,
                lineHeight: 1,
                letterSpacing: "normal",
              }}
            >
              <span
                aria-hidden="true"
                style={{
                  display: "block",
                  visibility: "hidden",
                  whiteSpace: "pre",
                  padding: "0 2px 0 4px",
                  pointerEvents: "none",
                }}
              >
                {name || "Untitled"}
              </span>
              <input
                size={1}
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  setDirty(true);
                }}
                title={name}
                style={{
                  position: "absolute",
                  inset: 0,
                  width: "100%",
                  height: "100%",
                  minWidth: 0,
                  boxSizing: "border-box",
                  font: "inherit",
                  color: color.ink,
                  border: "none",
                  background: "transparent",
                  padding: "0 2px 0 4px",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  outline: "none",
                }}
              />
            </div>
            <span
              title={`Status: ${automation.status}${dirty ? " (unsaved changes)" : ""}`}
              aria-label={`Status: ${automation.status}${dirty ? ", unsaved changes" : ""}`}
              style={{
                display: "inline-flex",
                alignItems: "center",
                height: 26,
                color: statusColor,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11,
                lineHeight: 1,
                letterSpacing: "0.45px",
                textTransform: "uppercase",
                whiteSpace: "nowrap",
                flexShrink: 0,
              }}
            >
              {automation.status}
            </span>
          </div>
        </div>

        {/* Center: connected folder tabs */}
        <div
          role="tablist"
          aria-label="Editor views"
          style={{
            display: "flex",
            alignItems: "flex-end",
            justifySelf: "center",
            height: "100%",
            gap: 2,
            flexShrink: 0,
          }}
        >
          {(["canvas", "runs", "tasks", "settings"] as const).map((t) => {
            const runCount = automation.stats?.total ?? 0;
            const active = tab === t;
            return (
              <button
                key={t}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(t)}
                style={{
                  height: 36,
                  padding: "0 14px",
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  borderTop: `3px solid ${active ? color.ink : "transparent"}`,
                  borderLeft: `3px solid ${active ? color.ink : "transparent"}`,
                  borderRight: `3px solid ${active ? color.ink : "transparent"}`,
                  borderBottom: `3px solid ${active ? color.bg : "transparent"}`,
                  background: active ? color.bg : "transparent",
                  color: active ? color.ink : color.ink60,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  lineHeight: 1,
                  letterSpacing: "0.45px",
                  textTransform: "uppercase",
                  cursor: "pointer",
                  whiteSpace: "nowrap",
                  boxSizing: "border-box",
                  transition: "color 120ms ease, background 120ms ease",
                }}
              >
                {t === "canvas"
                  ? "Canvas"
                  : t === "runs"
                    ? runCount > 0
                      ? `Runs (${runCount})`
                      : "Runs"
                    : t === "tasks"
                      ? "Tasks"
                      : "Settings"}
              </button>
            );
          })}
        </div>

        {/* Right: compact icon tools & actions */}
        <div style={{ display: "flex", alignItems: "center", justifySelf: "end", gap: 4, flexShrink: 0 }}>
          {tab === "canvas" && (
            <>
              <button
                type="button"
                title="Undo"
                aria-label="Undo"
                disabled={!past.length}
                onClick={undo}
                style={tbBtn({ iconOnly: true, disabled: !past.length })}
              >
                <UndoIcon sx={{ fontSize: 14 }} />
              </button>
              <button
                type="button"
                title="Redo"
                aria-label="Redo"
                disabled={!future.length}
                onClick={redo}
                style={tbBtn({ iconOnly: true, disabled: !future.length })}
              >
                <RedoIcon sx={{ fontSize: 14 }} />
              </button>
              <button
                type="button"
                title="Auto-layout"
                aria-label="Auto-layout"
                onClick={autoLayout}
                style={tbBtn({ iconOnly: true })}
              >
                <AutoFixHighIcon sx={{ fontSize: 14 }} />
              </button>
              <div style={{ width: 1, height: 18, background: color.rule, margin: "0 2px" }} />
            </>
          )}
          <button
            type="button"
            title="Simulate"
            aria-label="Simulate"
            onClick={() => {
              setSimOpen(true);
              simMutation.mutate();
            }}
            style={tbBtn({ iconOnly: true })}
          >
            <ScienceIcon sx={{ fontSize: 14 }} />
          </button>
          <button
            type="button"
            title="Validate"
            aria-label="Validate"
            disabled={validateMutation.isPending}
            onClick={() => validateMutation.mutate()}
            style={tbBtn({ iconOnly: true, disabled: validateMutation.isPending })}
          >
            <CheckCircleIcon sx={{ fontSize: 14 }} />
          </button>
          <button
            type="button"
            title={dirty ? "Save changes" : "Save"}
            disabled={saveMutation.isPending}
            onClick={() => saveMutation.mutate()}
            style={tbBtn({ variant: dirty ? "dirty" : "default", disabled: saveMutation.isPending })}
          >
            <SaveIcon sx={{ fontSize: 13 }} />
            {saveMutation.isPending ? "..." : "Save"}
          </button>
          {(automation.status === "draft" || automation.status === "stopped" || automation.status === "completed") && (
            <button
              type="button"
              disabled={lifecycleMutation.isPending}
              onClick={() => lifecycleMutation.mutate("start")}
              style={tbBtn({ variant: "primary", disabled: lifecycleMutation.isPending })}
            >
              <PlayArrowIcon sx={{ fontSize: 14 }} />
              Start
            </button>
          )}
          {automation.status === "active" && (
            <>
              <button
                type="button"
                title="Run now"
                aria-label="Run now"
                onClick={() => lifecycleMutation.mutate("run")}
                style={tbBtn({ iconOnly: true })}
              >
                <RefreshIcon sx={{ fontSize: 14 }} />
              </button>
              <button
                type="button"
                title="Pause"
                aria-label="Pause"
                onClick={() => lifecycleMutation.mutate("pause")}
                style={tbBtn({ iconOnly: true })}
              >
                <PauseIcon sx={{ fontSize: 14 }} />
              </button>
            </>
          )}
          {automation.status === "paused" && (
            <button
              type="button"
              onClick={() => lifecycleMutation.mutate("resume")}
              style={tbBtn({ variant: "primary" })}
            >
              <PlayArrowIcon sx={{ fontSize: 14 }} />
              Resume
            </button>
          )}
          {(automation.status === "active" || automation.status === "paused") && (
            <button
              type="button"
              title="Stop"
              aria-label="Stop"
              onClick={() => lifecycleMutation.mutate("stop")}
              style={tbBtn({ iconOnly: true, variant: "destructive" })}
            >
              <StopIcon sx={{ fontSize: 14 }} />
            </button>
          )}
        </div>
      </div>

      {banner && (
        <div
          style={{
            borderBottom: `2px solid ${color.ink}`,
            background: banner.kind === "ok" ? color.green : banner.kind === "warn" ? color.yellow : color.pink,
            padding: "5px 14px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 12,
            color: color.onAccent,
          }}
        >
          <span>{banner.text}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setBanner(null)}
            style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, color: color.onAccent, minWidth: 28, minHeight: 28, display: "grid", placeItems: "center" }}
          >
            ✕
          </button>
        </div>
      )}

      {/* Body */}
      {tab === "canvas" ? (
        <div style={{ flex: 1, display: "flex", minHeight: 0, overflow: "hidden" }}>
          <NodePalette
            selectedType={previewNode?.type ?? null}
            onPreviewNode={openPreviewNode}
            onAddNode={(type) => addNodeAt(type)}
          />

          <div
            ref={wrapperRef}
            onDrop={onDrop}
            onDragOver={(e) => {
              e.preventDefault();
              e.dataTransfer.dropEffect = "move";
            }}
            style={{ flex: 1, position: "relative", minWidth: 0, height: "100%" }}
          >
            <ReactFlow
              nodes={displayNodes}
              edges={displayEdges}
              nodeTypes={automationNodeTypes}
              edgeTypes={automationEdgeTypes}
              onNodesChange={(changes) => {
                onNodesChange(changes);
                if (
                  changes.getByType("position").some((c) => c.dragging === false) ||
                  changes.getByType("remove").length > 0
                ) {
                  setDirty(true);
                }
              }}
              onEdgesChange={(changes) => {
                onEdgesChange(changes);
                if (changes.getByType("remove").length > 0) setDirty(true);
              }}
              onConnect={onConnect}
              onNodeClick={(_e, node) => {
                setPreviewNode(null);
                setSelectedNodeId(node.id);
              }}
              onPaneClick={() => {
                setPreviewNode(null);
                setSelectedNodeId(null);
              }}
              snapToGrid
              snapGrid={[16, 16]}
              fitView
              minZoom={0.1}
              deleteKeyCode={["Backspace", "Delete"]}
              proOptions={{ hideAttribution: true }}
              style={{ background: color.bg }}
            >
              <Background variant={BackgroundVariant.Dots} gap={20} size={1.5} color="var(--canvas-dot)" />
              <Controls />
            </ReactFlow>
          </div>

          {(selectedNode || previewNode) && (() => {
            const activeInspectorNode = selectedNode ?? previewNode!;
            const isPreview = !selectedNode && Boolean(previewNode);
            return (
              <NodeInspector
                automationId={automation.id}
                node={activeInspectorNode}
                isPreview={isPreview}
                runtime={isPreview ? undefined : automation.nodeRuntime?.[activeInspectorNode.id]}
                parentNodes={isPreview ? [] : selectedParentNodes}
                accounts={accounts}
                socialAccounts={socialAccounts}
                templates={templates}
                leadSets={leadSets}
                leadSetId={leadSetId}
                autoEnrollNewLeads={autoEnrollNewLeads}
                sampleLeadsData={sampleLeadsData}
                onChangeAutomationMeta={(patch) => {
                  if (patch.leadSetId !== undefined) setLeadSetId(patch.leadSetId);
                  if (patch.autoEnrollNewLeads !== undefined) setAutoEnrollNewLeads(patch.autoEnrollNewLeads);
                  setDirty(true);
                }}
                onUpdateNodeData={updateNodeData}
                onAddNode={
                  isPreview
                    ? () => addNodeAt(activeInspectorNode.type, undefined, activeInspectorNode.data)
                    : undefined
                }
                onDeleteNode={deleteNode}
                incomingEdges={isPreview ? [] : selectedIncomingEdges}
                outgoingEdges={isPreview ? [] : selectedOutgoingEdges}
                onDeleteEdge={deleteEdge}
                onClose={() => {
                  setPreviewNode(null);
                  setSelectedNodeId(null);
                }}
              />
            );
          })()}
        </div>
      ) : tab === "runs" ? (
        <RunsTab automation={automation} />
      ) : tab === "tasks" ? (
        <div style={{ padding: 20, overflowY: "auto", flex: 1 }}>
          <TasksListView automationId={automation.id} />
        </div>
      ) : (
        <SettingsTab
          name={name}
          description={description}
          leadSetId={leadSetId}
          leadSets={leadSets}
          autoEnrollNewLeads={autoEnrollNewLeads}
          scheduleCron={scheduleCron}
          timezone={timezone}
          sendWindow={sendWindow}
          stopOnReply={stopOnReply}
          stopOnBounce={stopOnBounce}
          respectSuppression={respectSuppression}
          verifyMxBeforeSend={verifyMxBeforeSend}
          includeUnsubscribeFooter={includeUnsubscribeFooter}
          bouncePauseThresholdPct={bouncePauseThresholdPct}
          onChange={(patch) => {
            if (patch.name !== undefined) setName(patch.name);
            if (patch.description !== undefined) setDescription(patch.description);
            if (patch.leadSetId !== undefined) setLeadSetId(patch.leadSetId);
            if (patch.autoEnrollNewLeads !== undefined) setAutoEnrollNewLeads(patch.autoEnrollNewLeads);
            if (patch.scheduleCron !== undefined) setScheduleCron(patch.scheduleCron);
            if (patch.timezone !== undefined) setTimezone(patch.timezone);
            if (patch.sendWindow !== undefined) setSendWindow(patch.sendWindow);
            if (patch.stopOnReply !== undefined) setStopOnReply(patch.stopOnReply);
            if (patch.stopOnBounce !== undefined) setStopOnBounce(patch.stopOnBounce);
            if (patch.respectSuppression !== undefined) setRespectSuppression(patch.respectSuppression);
            if (patch.verifyMxBeforeSend !== undefined) setVerifyMxBeforeSend(patch.verifyMxBeforeSend);
            if (patch.includeUnsubscribeFooter !== undefined) setIncludeUnsubscribeFooter(patch.includeUnsubscribeFooter);
            if (patch.bouncePauseThresholdPct !== undefined) setBouncePauseThresholdPct(patch.bouncePauseThresholdPct);
            setDirty(true);
          }}
        />
      )}

      {/* Dry-run Workflow Simulator Modal */}
      {simOpen && (
        <div
          className="neo-scrim-enter"
          onClick={() => setSimOpen(false)}
          style={{ position: "fixed", inset: 0, background: scrim, zIndex: 1400, display: "grid", placeItems: "center", padding: 16 }}
        >
          <div
            className="neo-modal-enter"
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "min(680px, 100%)",
              maxHeight: "88vh",
              overflowY: "auto",
              background: color.bg,
              border: `3px solid ${color.ink}`,
              boxShadow: `6px 6px 0px ${color.ink}`,
              padding: 20,
              display: "flex",
              flexDirection: "column",
              gap: 12,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ margin: 0, fontFamily: font.head, fontSize: 18 }}>DRY-RUN WORKFLOW SIMULATOR</h3>
              <button
                type="button"
                onClick={() => setSimOpen(false)}
                style={{ border: `2px solid ${color.ink}`, background: color.white, width: 30, height: 30, display: "grid", placeItems: "center", cursor: "pointer" }}
              >
                <CloseIcon sx={{ fontSize: 16 }} />
              </button>
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
              <select
                value={simLeadId}
                onChange={(e) => setSimLeadId(e.target.value)}
                style={{ border: `2px solid ${color.ink}`, background: color.white, padding: "5px 8px", fontFamily: font.body, fontSize: 12.5 }}
              >
                <option value="">First lead / sample</option>
                {(sampleLeadsData?.items ?? []).map((l) => (
                  <option key={l.id} value={l.id}>{l.name || "Lead"} ({l.email || "no email"})</option>
                ))}
              </select>
              <label style={{ display: "flex", alignItems: "center", gap: 5, fontFamily: font.body, fontSize: 12 }}>
                <input type="checkbox" checked={simReplied} onChange={(e) => setSimReplied(e.target.checked)} />
                Simulate Replied
              </label>
              <select
                value={simVariant}
                onChange={(e) => setSimVariant(e.target.value as "a" | "b")}
                style={{ border: `2px solid ${color.ink}`, background: color.white, padding: "5px 8px", fontFamily: font.body, fontSize: 12.5 }}
              >
                <option value="a">A/B: Variant A</option>
                <option value="b">A/B: Variant B</option>
              </select>
              <NeoButton size="sm" loading={simMutation.isPending} onClick={() => simMutation.mutate()}>
                Run Trace
              </NeoButton>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {(simResult?.trace ?? []).map((step, i) => (
                <div key={`${step.nodeId}-${i}`} style={{ border: `2.5px solid ${color.ink}`, background: color.white, padding: 10 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                    <span>
                      <strong>{i + 1}. {step.label}</strong> ({step.nodeType} → {step.action})
                      {step.batchNote ? ` · ${step.batchNote}` : ""}
                    </span>
                    <span>{step.simulatedAt ? step.simulatedAt.slice(0, 16).replace("T", " ") : ""}</span>
                  </div>
                  <div style={{ fontFamily: font.body, fontSize: 12.5, marginTop: 3 }}>{step.summary}</div>
                  {step.subject && (
                    <div style={{ marginTop: 6, borderTop: `1.5px solid ${color.rule}`, paddingTop: 6, fontSize: 12 }}>
                      <div><strong>Subject:</strong> {step.subject}</div>
                      <pre style={{ margin: "4px 0 0", whiteSpace: "pre-wrap", fontFamily: font.body, fontSize: 11.5 }}>{step.bodyText}</pre>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function AutomationEditor() {
  return (
    <ReactFlowProvider>
      <EditorInner />
    </ReactFlowProvider>
  );
}
