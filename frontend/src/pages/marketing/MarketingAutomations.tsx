import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import AddIcon from "@mui/icons-material/Add";
import AccountTreeIcon from "@mui/icons-material/AccountTree";
import AutorenewIcon from "@mui/icons-material/Autorenew";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import LayersIcon from "@mui/icons-material/Layers";
import PauseIcon from "@mui/icons-material/Pause";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import RefreshIcon from "@mui/icons-material/Refresh";
import ScheduleIcon from "@mui/icons-material/Schedule";
import StopIcon from "@mui/icons-material/Stop";
import WarningAmberIcon from "@mui/icons-material/WarningAmber";
import CloseIcon from "@mui/icons-material/Close";
import { api } from "../../api/client";
import { marketingApi } from "../../api/marketing";
import type { Automation, AutomationStatus, LeadSetsResponse } from "../../types";
import { color, font, scrim, shadow } from "../../theme/neobrutalist";
import InlineWarning from "../../components/neo/InlineWarning";
import NeoButton from "../../components/neo/NeoButton";
import { SkeletonCard } from "../../components/neo/Skeleton";

const STATUS_STYLE: Record<AutomationStatus, { bg: string; glyph: string }> = {
  draft: { bg: color.sand, glyph: "○" },
  active: { bg: color.green, glyph: "●" },
  paused: { bg: color.yellow, glyph: "‖" },
  stopped: { bg: color.pink, glyph: "■" },
  completed: { bg: color.blue, glyph: "✓" },
};

const SET_COLOR_HEX: Record<string, string> = {
  yellow: color.yellow,
  blue: color.blue,
  green: color.green,
  pink: color.pink,
  purple: color.purple,
  sand: color.sand,
};

const inputStyle: React.CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  border: `3px solid ${color.ink}`,
  background: color.white,
  padding: "8px 10px",
  fontFamily: font.body,
  fontSize: 13,
  color: color.ink,
};

type CardBtnVariant = "primary" | "secondary" | "destructive";

function CardActionButton({
  children,
  variant = "secondary",
  iconOnly = false,
  title,
  ariaLabel,
  onClick,
}: {
  children: React.ReactNode;
  variant?: CardBtnVariant;
  iconOnly?: boolean;
  title?: string;
  ariaLabel?: string;
  onClick: () => void;
}) {
  const isPrimary = variant === "primary";
  const isDestructive = variant === "destructive";
  const bg = isPrimary ? color.blue : isDestructive ? color.pink : color.white;
  const fg = color.ink;

  return (
    <button
      type="button"
      title={title}
      aria-label={ariaLabel ?? title}
      onClick={onClick}
      className="neo-btn-liftable"
      style={{
        height: 26,
        width: iconOnly ? 26 : undefined,
        padding: iconOnly ? 0 : "0 9px",
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        gap: 4,
        border: `2px solid ${color.ink}`,
        background: bg,
        color: fg,
        fontFamily: font.body,
        fontWeight: 700,
        fontSize: 10.5,
        letterSpacing: "0.3px",
        textTransform: "uppercase",
        cursor: "pointer",
        whiteSpace: "nowrap",
        boxSizing: "border-box",
        boxShadow: isPrimary ? `2px 2px 0px ${color.ink}` : "none",
      }}
    >
      {children}
    </button>
  );
}

const META_DOT: React.CSSProperties = {
  color: color.rule,
  fontWeight: 700,
  userSelect: "none",
};

export default function MarketingAutomations() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [createOpen, setCreateOpen] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newLeadSetId, setNewLeadSetId] = useState("");
  const [newAutoEnroll, setNewAutoEnroll] = useState(true);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const pauseAllMut = useMutation({
    mutationFn: marketingApi.pauseAllAutomations,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["marketing-automations"] });
      setBanner({ kind: "ok", text: `Kill switch triggered: paused ${res.pausedCount} active automation(s).` });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const { data, isLoading } = useQuery({
    queryKey: ["marketing-automations"],
    queryFn: marketingApi.listAutomations,
    refetchInterval: 15_000,
  });

  const { data: leadSetsData } = useQuery({
    queryKey: ["lead-sets"],
    queryFn: () => api.get<LeadSetsResponse>("/api/lead-sets/"),
  });

  const leadSets = leadSetsData?.items ?? [];
  const allItems = data?.items ?? [];
  const items = categoryFilter === "all"
    ? allItems
    : allItems.filter((a) => (a.categories ?? []).includes(categoryFilter));
  const summary = data?.summary;

  const refresh = () => qc.invalidateQueries({ queryKey: ["marketing-automations"] });

  const createMutation = useMutation({
    mutationFn: () =>
      marketingApi.createAutomation({
        name: newName.trim(),
        description: newDesc.trim() || undefined,
        leadSetId: newLeadSetId || null,
        autoEnrollNewLeads: newAutoEnroll,
      }),
    onSuccess: (created) => {
      refresh();
      setCreateOpen(false);
      navigate(`/automations/${created.id}/editor`);
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const actionMutation = useMutation({
    mutationFn: async ({ id, action }: { id: string; action: "start" | "pause" | "resume" | "stop" | "run" | "dup" | "del" }) => {
      if (action === "start") return marketingApi.startAutomation(id);
      if (action === "pause") return marketingApi.pauseAutomation(id);
      if (action === "resume") return marketingApi.resumeAutomation(id);
      if (action === "stop") return marketingApi.stopAutomation(id);
      if (action === "run") return marketingApi.runAutomationNow(id);
      if (action === "dup") return marketingApi.duplicateAutomation(id);
      return marketingApi.deleteAutomation(id);
    },
    onSuccess: (_res, vars) => {
      refresh();
      if (vars.action === "run") setBanner({ kind: "ok", text: "Synced Lead Set and triggered an immediate execution tick." });
      else if (vars.action === "start") setBanner({ kind: "ok", text: "Automation started." });
      else if (vars.action === "pause") setBanner({ kind: "ok", text: "Automation paused." });
      else if (vars.action === "stop") setBanner({ kind: "ok", text: "Automation stopped." });
      else if (vars.action === "dup") setBanner({ kind: "ok", text: "Automation duplicated as draft." });
      else if (vars.action === "del") setBanner({ kind: "ok", text: "Automation deleted." });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 22 }}>
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <div style={{ minWidth: 0 }}>
            <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 30, color: color.ink }}>
              AUTOMATIONS
            </h1>
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0 }}>
            {(summary?.activeAutomations ?? 0) > 0 && (
              <NeoButton
                variant="destructive"
                size="sm"
                loading={pauseAllMut.isPending}
                onClick={() => {
                  if (confirm("Pause ALL active automations immediately?")) pauseAllMut.mutate();
                }}
              >
                <WarningAmberIcon sx={{ fontSize: 15, mr: 0.4 }} />
                Pause All
              </NeoButton>
            )}
            <NeoButton
              size="sm"
              onClick={() => {
                setNewName("");
                setNewDesc("");
                setNewLeadSetId(leadSets[0]?.id ?? "");
                setNewAutoEnroll(true);
                setCreateOpen(true);
              }}
            >
              <AddIcon sx={{ fontSize: 16, mr: 0.4 }} />
              New Automation
            </NeoButton>
          </div>
        </div>
        <p style={{ margin: "6px 0 0", fontFamily: font.body, fontSize: 13.5, color: color.ink60 }}>
          Build multi-step workflows for lead enrichment, AI qualification, data hygiene, CRM &amp; webhook sync, routing, and email outreach.
        </p>
      </div>

      {/* KPI Strip: max 3-4 cards per row on desktop (minmax 210px) */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 12 }}>
        {(() => {
          const totalEnrolled = summary?.totalEnrolled ?? 0;
          const uniqueEnrolled = summary?.uniqueEnrolled ?? totalEnrolled;
          const totalRunning = summary?.totalRunning ?? 0;
          const inactiveQueued = summary?.totalInactiveQueued ?? 0;
          return [
            {
              label: "Active Flows",
              value: `${summary?.activeAutomations ?? 0} / ${summary?.totalAutomations ?? 0}`,
              sub: summary?.pausedAutomations ? `${summary.pausedAutomations} paused` : undefined,
              bg: color.green,
            },
            {
              label: "Enrolled Leads",
              value: uniqueEnrolled.toLocaleString(),
              sub: uniqueEnrolled !== totalEnrolled ? `${totalEnrolled.toLocaleString()} total across flows` : undefined,
              bg: color.white,
            },
            {
              label: "Running Now",
              value: totalRunning.toLocaleString(),
              sub: inactiveQueued > 0 ? `${inactiveQueued.toLocaleString()} queued in inactive flows` : undefined,
              bg: color.yellow,
            },
            {
              label: "Steps Executed",
              value: (summary?.totalStepsExecuted ?? 0).toLocaleString(),
              bg: color.blue,
            },
            {
              label: "Completed",
              value: (summary?.totalCompleted ?? 0).toLocaleString(),
              bg: color.green,
            },
            {
              label: "Failed",
              value: (summary?.totalFailed ?? 0).toLocaleString(),
              bg: color.pink,
            },
          ];
        })().map((kpi) => {
          const isAccent = kpi.bg !== color.white;
          return (
            <div
              key={kpi.label}
              style={{
                border: `3px solid ${color.ink}`,
                background: kpi.bg,
                boxShadow: shadow.sm,
                padding: "12px 14px",
                display: "flex",
                flexDirection: "column",
                gap: 2,
              }}
            >
              <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 10.5, letterSpacing: "0.4px", textTransform: "uppercase", color: isAccent ? color.ink : color.ink60 }}>
                {kpi.label}
              </div>
              <div style={{ fontFamily: font.head, fontSize: 26, color: color.ink, fontVariantNumeric: "tabular-nums" }}>
                {kpi.value}
              </div>
              {kpi.sub && (
                <div style={{ fontFamily: font.mono, fontSize: 10.5, color: color.ink, opacity: 0.78 }}>
                  {kpi.sub}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Category Filter Pills */}
      {allItems.length > 0 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
          {[
            { key: "all", label: `All (${allItems.length})` },
            { key: "enrichment", label: "Enrichment" },
            { key: "ai", label: "AI" },
            { key: "crm", label: "CRM & Webhooks" },
            { key: "routing", label: "Routing" },
            { key: "email", label: "Outreach" },
          ].map((f) => {
            const active = categoryFilter === f.key;
            return (
              <button
                key={f.key}
                type="button"
                onClick={() => setCategoryFilter(f.key)}
                style={{
                  border: `2.5px solid ${color.ink}`,
                  background: active ? color.yellow : color.white,
                  boxShadow: active ? shadow.sm : "none",
                  padding: "4px 10px",
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  textTransform: "uppercase",
                  color: color.ink,
                  cursor: "pointer",
                }}
              >
                {f.label}
              </button>
            );
          })}
        </div>
      )}

      {banner && (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: banner.kind === "ok" ? color.green : color.pink,
            padding: "10px 14px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 13,
            color: color.ink,
          }}
        >
          <span>{banner.text}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setBanner(null)}
            style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, color: color.ink, padding: 4 }}
          >
            ✕
          </button>
        </div>
      )}

      {/* List */}
      {isLoading ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <SkeletonCard height={120} />
          <SkeletonCard height={120} />
        </div>
      ) : items.length === 0 ? (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: color.white,
            boxShadow: shadow.sm,
            padding: 40,
            textAlign: "center",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 12,
          }}
        >
          <AccountTreeIcon sx={{ fontSize: 40, color: color.ink }} />
          <div style={{ fontFamily: font.head, fontSize: 20, color: color.ink }}>No automations yet</div>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 13.5, color: color.ink60, maxWidth: 480 }}>
            {categoryFilter === "all"
              ? "Create an automation, assign one of your Lead Sets, and wire together enrichment, AI qualification, conditions, webhooks, CRM sync, lead updates, or email outreach."
              : "No automations match the selected category filter."}
          </p>
          {categoryFilter === "all" ? (
            <NeoButton size="sm" onClick={() => setCreateOpen(true)}>
              Create First Automation
            </NeoButton>
          ) : (
            <NeoButton size="sm" variant="secondary" onClick={() => setCategoryFilter("all")}>
              Show All Automations
            </NeoButton>
          )}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {items.map((auto: Automation) => {
            const st = STATUS_STYLE[auto.status] ?? STATUS_STYLE.draft;
            const enrolled = auto.stats?.total ?? 0;
            const rawQueued = (auto.stats?.pending ?? 0) + (auto.stats?.waiting ?? 0) + (auto.stats?.active ?? 0);
            const isFlowActive = auto.status === "active";
            const running = isFlowActive ? rawQueued : 0;
            const queuedInactive = isFlowActive ? 0 : rawQueued;
            const completed = auto.stats?.completed ?? 0;
            const failed = auto.stats?.failed ?? 0;
            const replied = auto.stats?.replied ?? 0;
            const showEmail = Boolean(
              auto.hasEmailNodes ||
              (auto.stats?.emailsSent ?? 0) > 0 ||
              replied > 0 ||
              (auto.stats?.bounced ?? 0) > 0,
            );

            const keyStats = [
              { label: "Enrolled", val: enrolled },
              isFlowActive
                ? { label: "Running", val: running }
                : { label: "Queued", val: queuedInactive },
              { label: "Done", val: completed },
              { label: "Failed", val: failed },
              ...(showEmail ? [{ label: "Replied", val: replied }] : []),
            ];

            const statsTooltip = [
              `Enrolled: ${enrolled.toLocaleString()}`,
              isFlowActive
                ? `Running: ${running.toLocaleString()}`
                : `Queued (flow ${auto.status}): ${queuedInactive.toLocaleString()}`,
              `Steps executed: ${(auto.stats?.stepsExecuted ?? 0).toLocaleString()}`,
              `Enriched: ${(auto.stats?.stepsEnriched ?? 0).toLocaleString()}`,
              `Completed: ${completed.toLocaleString()}`,
              `Failed: ${failed.toLocaleString()}`,
              `Suppressed: ${(auto.stats?.suppressed ?? 0).toLocaleString()}`,
              ...(showEmail
                ? [
                    `Sent: ${(auto.stats?.emailsSent ?? 0).toLocaleString()}`,
                    `Replied: ${replied.toLocaleString()}`,
                    `Bounced: ${(auto.stats?.bounced ?? 0).toLocaleString()}`,
                  ]
                : []),
            ].join(" · ");

            return (
              <div
                key={auto.id}
                style={{
                  border: `3px solid ${color.ink}`,
                  background: color.white,
                  boxShadow: shadow.sm,
                  display: "flex",
                  alignItems: "stretch",
                  overflow: "hidden",
                }}
              >
                {/* Status color rail */}
                <div
                  title={`Status: ${auto.status}`}
                  aria-hidden="true"
                  style={{
                    width: 6,
                    flexShrink: 0,
                    background: st.bg,
                    borderRight: `2px solid ${color.ink}`,
                  }}
                />

                <div
                  style={{
                    flex: 1,
                    minWidth: 0,
                    padding: "12px 16px",
                    display: "flex",
                    flexWrap: "wrap",
                    alignItems: "center",
                    gap: "10px 24px",
                  }}
                >
                  {/* Left: identity */}
                  <div style={{ flex: "1 1 240px", minWidth: 0, display: "flex", flexDirection: "column", gap: 3 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                      <div
                        onClick={() => navigate(`/automations/${auto.id}/editor`)}
                        title={auto.description || auto.name}
                        style={{
                          fontFamily: font.head,
                          fontSize: 16.5,
                          lineHeight: 1.25,
                          color: color.ink,
                          cursor: "pointer",
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        }}
                      >
                        {auto.name}
                      </div>
                      <span
                        style={{
                          flexShrink: 0,
                          fontFamily: font.body,
                          fontWeight: 700,
                          fontSize: 9.5,
                          letterSpacing: "0.45px",
                          textTransform: "uppercase",
                          color: color.ink60,
                        }}
                      >
                        {auto.status}
                      </span>
                    </div>

                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 7,
                        flexWrap: "wrap",
                        fontFamily: font.body,
                        fontSize: 11.5,
                        color: color.ink60,
                        minWidth: 0,
                      }}
                    >
                      <span style={{ display: "inline-flex", alignItems: "center", gap: 4, color: auto.leadSetName ? color.ink : color.ink60, fontWeight: auto.leadSetName ? 600 : 400 }}>
                        {auto.leadSetName ? (
                          <span
                            aria-hidden="true"
                            style={{
                              width: 7,
                              height: 7,
                              background: SET_COLOR_HEX[auto.leadSetColor ?? "sand"] ?? color.sand,
                              border: `1px solid ${color.ink}`,
                              display: "inline-block",
                              flexShrink: 0,
                            }}
                          />
                        ) : (
                          <LayersIcon sx={{ fontSize: 12 }} />
                        )}
                        {auto.leadSetName ?? "No lead set"}
                      </span>

                      {auto.typeTags && auto.typeTags.length > 0 && (
                        <>
                          <span aria-hidden="true" style={META_DOT}>·</span>
                          <span style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: "0.3px", textTransform: "uppercase" }}>
                            {auto.typeTags.slice(0, 2).join(" · ")}
                            {auto.typeTags.length > 2 ? ` +${auto.typeTags.length - 2}` : ""}
                          </span>
                        </>
                      )}

                      {auto.autoEnrollNewLeads && (
                        <span
                          title="Auto-enrolls new leads added to this Lead Set"
                          style={{ display: "inline-flex", alignItems: "center", color: color.ink60 }}
                        >
                          <AutorenewIcon sx={{ fontSize: 13 }} />
                        </span>
                      )}

                      {auto.scheduleCron && (
                        <span
                          title={`Schedule: ${auto.scheduleCron} (${auto.timezone})`}
                          style={{ display: "inline-flex", alignItems: "center", gap: 3, fontFamily: font.mono, fontSize: 10.5 }}
                        >
                          <ScheduleIcon sx={{ fontSize: 12 }} />
                          {auto.scheduleCron}
                        </span>
                      )}
                    </div>

                    {auto.description && (
                      <div
                        title={auto.description}
                        style={{
                          fontFamily: font.body,
                          fontSize: 12,
                          color: color.ink60,
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        }}
                      >
                        {auto.description}
                      </div>
                    )}

                    {auto.pausedReason && (
                      <div style={{ marginTop: 4 }}>
                        <InlineWarning>
                          <span style={{ fontSize: 11.5 }}>{auto.pausedReason}</span>
                        </InlineWarning>
                      </div>
                    )}
                  </div>

                  {/* Middle: scannable numeric columns (no boxes) */}
                  <div
                    title={statsTooltip}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 18,
                      flexShrink: 0,
                      cursor: "default",
                    }}
                  >
                    {keyStats.map((stat) => (
                      <div
                        key={stat.label}
                        style={{
                          display: "flex",
                          flexDirection: "column",
                          alignItems: "center",
                          minWidth: 44,
                        }}
                      >
                        <span
                          style={{
                            fontFamily: font.head,
                            fontSize: 17,
                            lineHeight: 1.1,
                            fontVariantNumeric: "tabular-nums",
                            color: stat.val > 0 ? color.ink : color.ink60,
                            opacity: stat.val > 0 ? 1 : 0.45,
                          }}
                        >
                          {stat.val.toLocaleString()}
                        </span>
                        <span
                          style={{
                            fontFamily: font.body,
                            fontWeight: 700,
                            fontSize: 9,
                            letterSpacing: "0.45px",
                            textTransform: "uppercase",
                            color: color.ink60,
                            marginTop: 2,
                          }}
                        >
                          {stat.label}
                        </span>
                      </div>
                    ))}
                  </div>

                  {/* Right: compact actions (icon-first) */}
                  <div style={{ display: "flex", alignItems: "center", gap: 4, flexShrink: 0 }}>
                    <CardActionButton variant="primary" title="Open workflow editor" ariaLabel={`Edit ${auto.name}`} onClick={() => navigate(`/automations/${auto.id}/editor`)}>
                      <AccountTreeIcon sx={{ fontSize: 13 }} />
                      Edit
                    </CardActionButton>
                    {(auto.status === "draft" || auto.status === "stopped" || auto.status === "completed") && (
                      <CardActionButton iconOnly title="Start automation" ariaLabel={`Start ${auto.name}`} onClick={() => actionMutation.mutate({ id: auto.id, action: "start" })}>
                        <PlayArrowIcon sx={{ fontSize: 15 }} />
                      </CardActionButton>
                    )}
                    {auto.status === "active" && (
                      <>
                        <CardActionButton iconOnly title="Run now" ariaLabel={`Run ${auto.name} now`} onClick={() => actionMutation.mutate({ id: auto.id, action: "run" })}>
                          <RefreshIcon sx={{ fontSize: 14 }} />
                        </CardActionButton>
                        <CardActionButton iconOnly title="Pause automation" ariaLabel={`Pause ${auto.name}`} onClick={() => actionMutation.mutate({ id: auto.id, action: "pause" })}>
                          <PauseIcon sx={{ fontSize: 14 }} />
                        </CardActionButton>
                      </>
                    )}
                    {auto.status === "paused" && (
                      <CardActionButton iconOnly title="Resume automation" ariaLabel={`Resume ${auto.name}`} onClick={() => actionMutation.mutate({ id: auto.id, action: "resume" })}>
                        <PlayArrowIcon sx={{ fontSize: 15 }} />
                      </CardActionButton>
                    )}
                    {(auto.status === "active" || auto.status === "paused") && (
                      <CardActionButton iconOnly variant="destructive" title="Stop automation" ariaLabel={`Stop ${auto.name}`} onClick={() => actionMutation.mutate({ id: auto.id, action: "stop" })}>
                        <StopIcon sx={{ fontSize: 14 }} />
                      </CardActionButton>
                    )}
                    <CardActionButton
                      iconOnly
                      title="Duplicate automation"
                      ariaLabel={`Duplicate ${auto.name}`}
                      onClick={() => actionMutation.mutate({ id: auto.id, action: "dup" })}
                    >
                      <ContentCopyIcon sx={{ fontSize: 13 }} />
                    </CardActionButton>
                    <CardActionButton
                      iconOnly
                      variant="destructive"
                      title="Delete automation"
                      ariaLabel={`Delete ${auto.name}`}
                      onClick={() => {
                        if (confirm(`Delete automation "${auto.name}" and all its run logs?`)) {
                          actionMutation.mutate({ id: auto.id, action: "del" });
                        }
                      }}
                    >
                      <DeleteOutlineIcon sx={{ fontSize: 14 }} />
                    </CardActionButton>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* New Automation Modal */}
      {createOpen && (
        <div
          onClick={() => setCreateOpen(false)}
          style={{
            position: "fixed",
            inset: 0,
            background: scrim,
            zIndex: 1300,
            display: "grid",
            placeItems: "center",
            padding: 16,
          }}
        >
          <form
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              if (!newName.trim()) return;
              createMutation.mutate();
            }}
            style={{
              width: "min(500px, 100%)",
              background: color.bg,
              border: `3px solid ${color.ink}`,
              boxShadow: shadow.md,
              padding: 24,
              display: "flex",
              flexDirection: "column",
              gap: 14,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 22, color: color.ink }}>
                NEW AUTOMATION
              </h2>
              <button
                type="button"
                aria-label="Close modal"
                onClick={() => setCreateOpen(false)}
                style={{ border: `2px solid ${color.ink}`, background: color.white, width: 32, height: 32, display: "grid", placeItems: "center", cursor: "pointer", color: color.ink }}
              >
                <CloseIcon sx={{ fontSize: 18 }} />
              </button>
            </div>

            <div>
              <label style={{ display: "block", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", marginBottom: 4 }}>
                Automation Name *
              </label>
              <input
                required
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="e.g. Austin Plumbers Cold Outreach"
                style={inputStyle}
              />
            </div>

            <div>
              <label style={{ display: "block", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", marginBottom: 4 }}>
                Description
              </label>
              <input
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
                placeholder="Clean data, enrich contacts, qualify with AI, sync to CRM..."
                style={inputStyle}
              />
            </div>

            <div>
              <label style={{ display: "block", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", marginBottom: 4 }}>
                Assign Lead Set
              </label>
              <select
                value={newLeadSetId}
                onChange={(e) => setNewLeadSetId(e.target.value)}
                style={inputStyle}
              >
                <option value="">Select later…</option>
                {leadSets.map((ls) => (
                  <option key={ls.id} value={ls.id}>
                    {ls.name} ({ls.leadsCount} leads)
                  </option>
                ))}
              </select>
              {leadSets.length === 0 && (
                <div style={{ marginTop: 6 }}>
                  <InlineWarning>
                    <span style={{ fontSize: 11.5 }}>
                      No Lead Sets created yet — you can still build the workflow now and assign a Lead Set before starting.
                    </span>
                  </InlineWarning>
                </div>
              )}
            </div>

            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={newAutoEnroll}
                onChange={(e) => setNewAutoEnroll(e.target.checked)}
              />
              Automatically enroll new leads added to this Lead Set
            </label>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 6 }}>
              <NeoButton variant="secondary" onClick={() => setCreateOpen(false)}>
                Cancel
              </NeoButton>
              <NeoButton type="submit" loading={createMutation.isPending}>
                Create & Open Editor
              </NeoButton>
            </div>
          </form>
        </div>
      )}

    </div>
  );
}
