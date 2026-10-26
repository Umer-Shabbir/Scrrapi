import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { marketingApi } from "../../api/marketing";
import { color, font, shadow, textColor } from "../../theme/neobrutalist";
import { SkeletonCard } from "../../components/neo/Skeleton";

type ReportsTab = "overview" | "workflows" | "nodes" | "outreach";

const CATEGORY_COLORS: Record<string, string> = {
  enrichment: color.yellow,
  ai: color.purple,
  email: color.blue,
  crm: color.green,
  routing: color.orange,
  logic: color.sand,
};

const TYPE_SWATCH: Record<string, string> = {
  Enrichment: color.yellow,
  AI: color.purple,
  Outreach: color.blue,
  "CRM & Webhooks": color.green,
  Routing: color.orange,
  Logic: color.sand,
  "Multi-Step": color.yellow,
  Workflow: color.sand,
};

function outcomeColor(outcome: string): string {
  if (outcome === "enriched" || outcome === "completed" || outcome === "webhook_sent") {
    return color.green;
  }
  if (outcome === "sent" || outcome === "updated_lead") return color.blue;
  if (outcome === "failed") return color.pink;
  if (outcome === "waiting" || outcome.startsWith("branched_") || outcome.startsWith("split_")) {
    return color.yellow;
  }
  return color.sand;
}

function formatOutcome(outcome: string): string {
  return outcome.replace(/_/g, " ");
}

function formatNodeType(nodeType: string): string {
  return nodeType.replace(/_/g, " ");
}

function formatShortDate(isoDate: string): string {
  const parts = isoDate.split("-");
  if (parts.length !== 3) return isoDate;
  return `${parts[1]}/${parts[2]}`;
}

function ColorSwatch({ bg }: { bg: string }) {
  return (
    <span
      aria-hidden="true"
      style={{
        width: 8,
        height: 8,
        background: bg,
        border: `1.5px solid ${color.ink}`,
        display: "inline-block",
        flexShrink: 0,
      }}
    />
  );
}

function KpiCard({
  label,
  value,
  sub,
  accent,
}: {
  label: string;
  value: string | number;
  sub?: string;
  accent: string;
}) {
  return (
    <div
      style={{
        border: `3px solid ${color.ink}`,
        borderTop: `6px solid ${accent}`,
        background: color.white,
        boxShadow: shadow.sm,
        padding: "11px 14px",
        display: "flex",
        flexDirection: "column",
        gap: 3,
      }}
    >
      <div
        style={{
          fontFamily: font.body,
          fontWeight: 700,
          fontSize: 11,
          textTransform: "uppercase",
          letterSpacing: "0.45px",
          color: color.ink60,
        }}
      >
        {label}
      </div>
      <div
        style={{
          fontFamily: font.head,
          fontSize: 24,
          lineHeight: 1.15,
          fontVariantNumeric: "tabular-nums",
          color: color.ink,
        }}
      >
        {value}
      </div>
      {sub && (
        <div
          style={{
            fontFamily: font.mono,
            fontSize: 11,
            color: color.ink60,
          }}
        >
          {sub}
        </div>
      )}
    </div>
  );
}

export default function MarketingAnalytics() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<ReportsTab>("overview");
  const { data, isLoading } = useQuery({
    queryKey: ["marketing-analytics"],
    queryFn: marketingApi.getAnalytics,
    refetchInterval: 20_000,
  });

  if (isLoading || !data) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        <SkeletonCard height={64} />
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 12 }}>
          <SkeletonCard height={88} />
          <SkeletonCard height={88} />
          <SkeletonCard height={88} />
          <SkeletonCard height={88} />
        </div>
        <SkeletonCard height={220} />
      </div>
    );
  }

  const ov = data.overview;
  const categories = data.categories ?? [];
  const stepOutcomes = data.stepOutcomes ?? [];
  const nodePerformance = data.nodePerformance ?? [];
  const dailyActivity = data.dailyActivity ?? [];
  const maxDaily = Math.max(1, ...dailyActivity.map((d) => d.total));
  const totalSteps = ov.totalStepsExecuted ?? 0;
  const uniqueEnrolled = ov.uniqueEnrolled ?? ov.totalEnrolled;
  const runningActive = ov.runningEnrollments ?? 0;
  const inactiveQueued = ov.inactiveQueuedEnrollments ?? 0;
  const hasOutreachData =
    ov.totalSent > 0 ||
    ov.totalReplied > 0 ||
    ov.totalBounced > 0 ||
    data.abVariants.length > 0 ||
    data.accounts.length > 0;
  const nonZeroCategories = categories.filter((c) => c.flowsCount > 0 || c.runs > 0);
  const displayCategories = nonZeroCategories.length > 0 ? nonZeroCategories : categories;

  const tabs: { id: ReportsTab; label: string }[] = [
    { id: "overview", label: "Overview" },
    { id: "workflows", label: `Workflows (${data.automations.length})` },
    { id: "nodes", label: `Node Reliability (${nodePerformance.length})` },
    ...(hasOutreachData ? [{ id: "outreach" as const, label: `Outreach & Senders (${data.accounts.length})` }] : []),
  ];

  const activeTab: ReportsTab = tab === "outreach" && !hasOutreachData ? "overview" : tab;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      {/* Header */}
      <div>
        <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 28, color: color.ink }}>
          REPORTS
        </h1>
        <p style={{ margin: "4px 0 0", fontFamily: font.body, fontSize: 13, color: color.ink60, maxWidth: "65ch" }}>
          Execution volume, completion rates, and node reliability across all workflows.
        </p>
      </div>

      {/* Tab Strip */}
      <div role="tablist" aria-label="Report sections" style={{ display: "flex", flexWrap: "wrap", gap: 6, borderBottom: `3px solid ${color.ink}`, paddingBottom: 0 }}>
        {tabs.map((t) => {
          const isSelected = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={isSelected}
              onClick={() => setTab(t.id)}
              className="neo-tab-btn"
              style={{
                border: `3px solid ${color.ink}`,
                borderBottom: isSelected ? `3px solid ${color.yellow}` : `3px solid ${color.ink}`,
                marginBottom: -3,
                padding: "8px 14px",
                background: isSelected ? color.yellow : color.white,
                color: isSelected ? color.onAccent : color.ink,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11.5,
                textTransform: "uppercase",
                letterSpacing: "0.35px",
                cursor: "pointer",
              }}
            >
              {t.label}
            </button>
          );
        })}
      </div>

      {activeTab === "overview" && (
        <div key="overview" className="neo-tab-enter" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {/* Overview KPIs: 3x2 / 6-across balanced grid (T6) */}
          <div className="neo-kpi-grid-6">
            <KpiCard
              label="Active Flows"
              value={`${ov.activeAutomations.toLocaleString()} / ${ov.totalAutomations.toLocaleString()}`}
              sub={`${(ov.pausedAutomations ?? 0).toLocaleString()} paused · ${(ov.draftAutomations ?? 0).toLocaleString()} draft`}
              accent={color.blue}
            />
            <KpiCard
              label="Enrolled Leads"
              value={uniqueEnrolled.toLocaleString()}
              sub={
                uniqueEnrolled !== ov.totalEnrolled
                  ? `${ov.totalEnrolled.toLocaleString()} enrollments across flows`
                  : undefined
              }
              accent={color.ink}
            />
            <KpiCard
              label="Running Now"
              value={runningActive.toLocaleString()}
              sub={
                inactiveQueued > 0
                  ? `${inactiveQueued.toLocaleString()} queued in inactive flows`
                  : undefined
              }
              accent={color.yellow}
            />
            <KpiCard
              label="Completion Rate"
              value={`${ov.completionRatePct ?? 0}%`}
              sub={`${(ov.completedEnrollments ?? 0).toLocaleString()} of ${ov.totalEnrolled.toLocaleString()} enrollments`}
              accent={color.green}
            />
            <KpiCard
              label="Steps Executed"
              value={totalSteps.toLocaleString()}
              sub={`${ov.stepSuccessRatePct ?? 0}% no-error · ${(ov.stepsSkipped ?? 0).toLocaleString()} skipped`}
              accent={color.purple}
            />
            <KpiCard
              label="Failed"
              value={(ov.failedEnrollments ?? 0).toLocaleString()}
              sub={`${(ov.stepsFailed ?? 0).toLocaleString()} failed steps (${ov.failureRatePct ?? 0}%)`}
              accent={(ov.failedEnrollments ?? 0) > 0 || (ov.stepsFailed ?? 0) > 0 ? color.pink : color.rule}
            />
          </div>

          {/* 14-Day Execution Activity Chart */}
          <div
            style={{
              border: `3px solid ${color.ink}`,
              background: color.white,
              boxShadow: shadow.sm,
              padding: 18,
              display: "flex",
              flexDirection: "column",
              gap: 12,
            }}
          >
            <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
              <div style={{ fontFamily: font.head, fontSize: 15, color: color.ink }}>
                ACTIVITY · LAST 14 DAYS
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 14, fontFamily: font.mono, fontSize: 11, color: color.ink }}>
                {[
                  { label: "Enriched", bg: color.green },
                  { label: "Actions", bg: color.yellow },
                  { label: "Sent", bg: color.blue },
                  { label: "Failed", bg: color.pink },
                ].map((l) => (
                  <span key={l.label} style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                    <ColorSwatch bg={l.bg} />
                    {l.label}
                  </span>
                ))}
              </div>
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: `repeat(${Math.max(dailyActivity.length, 1)}, 1fr)`,
                gap: 6,
                alignItems: "end",
                height: dailyActivity.filter((d) => d.total > 0).length <= 2 ? 104 : 136,
                paddingTop: 8,
                borderBottom: `2px solid ${color.ink}`,
              }}
            >
              {dailyActivity.map((d, idx) => {
                const totalPct = d.total > 0 ? Math.max(8, (d.total / maxDaily) * 100) : 0;
                const seg = (val: number) => (d.total > 0 ? `${(val / d.total) * 100}%` : "0%");
                return (
                  <div
                    key={d.date}
                    title={`${d.date}: ${d.total.toLocaleString()} total (${d.enriched.toLocaleString()} enriched, ${d.actions.toLocaleString()} actions, ${d.emailsSent.toLocaleString()} sent, ${d.failed.toLocaleString()} failed)`}
                    style={{ display: "flex", flexDirection: "column", alignItems: "center", height: "100%", justifyContent: "flex-end", gap: 4 }}
                  >
                    <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60, fontVariantNumeric: "tabular-nums" }}>
                      {d.total > 0 ? d.total.toLocaleString() : ""}
                    </div>
                    <div
                      className={d.total > 0 ? "neo-bar-enter" : undefined}
                      style={{
                        width: "100%",
                        maxWidth: 32,
                        height: d.total > 0 ? `${totalPct}%` : "2px",
                        border: d.total > 0 ? `2px solid ${color.ink}` : `1px solid ${color.rule}`,
                        background: d.total > 0 ? color.white : color.sand,
                        display: "flex",
                        flexDirection: "column-reverse",
                        overflow: "hidden",
                        boxSizing: "border-box",
                        ["--neo-delay" as string]: `${Math.min(idx, 13) * 16}ms`,
                      }}
                    >
                      {d.enriched > 0 && <div style={{ height: seg(d.enriched), background: color.green }} />}
                      {d.actions > 0 && <div style={{ height: seg(d.actions), background: color.yellow }} />}
                      {d.emailsSent > 0 && <div style={{ height: seg(d.emailsSent), background: color.blue }} />}
                      {d.failed > 0 && <div style={{ height: seg(d.failed), background: color.pink }} />}
                    </div>
                  </div>
                );
              })}
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: `repeat(${Math.max(dailyActivity.length, 1)}, 1fr)`,
                gap: 6,
                textAlign: "center",
                fontFamily: font.mono,
                fontSize: 11,
                color: color.ink60,
              }}
            >
              {dailyActivity.map((d, idx) => (
                <span key={d.date}>
                  {idx % 2 === 0 || idx === dailyActivity.length - 1 ? formatShortDate(d.date) : ""}
                </span>
              ))}
            </div>
          </div>

          {/* Category Breakdown + Step Outcomes — hide single-bucket panels (T7/T22) */}
          {(nonZeroCategories.length > 1 || stepOutcomes.length > 1) && (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 16 }}>
            {nonZeroCategories.length > 1 && (
            <div
              style={{
                border: `3px solid ${color.ink}`,
                background: color.white,
                boxShadow: shadow.sm,
                padding: 18,
                display: "flex",
                flexDirection: "column",
                gap: 12,
              }}
            >
              <div style={{ fontFamily: font.head, fontSize: 15, color: color.ink }}>
                BY CATEGORY
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {displayCategories.map((cat) => {
                  const bg = CATEGORY_COLORS[cat.category] ?? color.sand;
                  const sharePct = totalSteps > 0 ? Math.round((cat.runs / totalSteps) * 100) : 0;
                  return (
                    <div key={cat.category} style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <ColorSwatch bg={bg} />
                          <span
                            style={{
                              fontFamily: font.body,
                              fontWeight: 700,
                              fontSize: 11.5,
                              textTransform: "uppercase",
                              letterSpacing: "0.3px",
                              color: color.ink,
                            }}
                          >
                            {cat.label}
                          </span>
                          <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                            {cat.flowsCount}
                          </span>
                        </div>
                        <div style={{ fontFamily: font.mono, fontSize: 11.5, fontVariantNumeric: "tabular-nums", color: color.ink60 }}>
                          <strong style={{ color: color.ink }}>{cat.runs.toLocaleString()}</strong> ({sharePct}%)
                          {cat.failed > 0 && (
                            <span style={{ color: textColor.pink, fontWeight: 700, marginLeft: 6 }}>{cat.failed.toLocaleString()} fail</span>
                          )}
                        </div>
                      </div>
                      <div style={{ height: 8, background: color.sand, border: `1.5px solid ${color.ink}` }}>
                        <div style={{ height: "100%", width: `${sharePct}%`, background: bg }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
            )}

            {stepOutcomes.length > 1 && (
            <div
              style={{
                border: `3px solid ${color.ink}`,
                background: color.white,
                boxShadow: shadow.sm,
                padding: 18,
                display: "flex",
                flexDirection: "column",
                gap: 12,
              }}
            >
              <div style={{ fontFamily: font.head, fontSize: 15, color: color.ink }}>
                STEP OUTCOMES
              </div>
              {stepOutcomes.length === 0 ? (
                <div style={{ fontFamily: font.body, fontSize: 12.5, color: color.ink60, padding: "12px 0" }}>
                  No step executions recorded yet.
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {stepOutcomes.slice(0, 8).map((o) => {
                    const bg = outcomeColor(o.outcome);
                    return (
                      <div key={o.outcome} style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                        <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11.5 }}>
                          <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontFamily: font.mono, fontWeight: 700, textTransform: "uppercase", color: color.ink }}>
                            <ColorSwatch bg={bg} />
                            {formatOutcome(o.outcome)}
                          </span>
                          <span style={{ fontFamily: font.mono, fontSize: 11.5, fontVariantNumeric: "tabular-nums", color: color.ink60 }}>
                            <strong style={{ color: color.ink }}>{o.count.toLocaleString()}</strong> ({o.pct}%)
                          </span>
                        </div>
                        <div style={{ height: 8, background: color.sand, border: `1.5px solid ${color.ink}` }}>
                          <div style={{ height: "100%", width: `${o.pct}%`, background: bg }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
            )}
          </div>
          )}
        </div>
      )}

      {/* Per-Automation Performance Table */}
      {activeTab === "workflows" && (
        <div key="workflows" className="neo-tab-enter" style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, overflowX: "auto" }}>
          <div style={{ padding: "12px 16px", borderBottom: `2.5px solid ${color.ink}`, fontFamily: font.head, fontSize: 15, color: color.ink }}>
            AUTOMATION PERFORMANCE
          </div>
          <table style={{ width: "100%", minWidth: 720, borderCollapse: "collapse", fontFamily: font.body, fontSize: 12.5 }}>
            <thead>
              <tr style={{ background: color.sand, borderBottom: `2px solid ${color.ink}`, textAlign: "left" }}>
                {["Automation", "Status", "Enrolled", "Running / Queued", "Done", "Done %", "Steps", "Failed"].map((h) => (
                  <th key={h} scope="col" style={{ padding: "9px 12px", fontSize: 11, letterSpacing: "0.4px", textTransform: "uppercase", color: color.ink, whiteSpace: "nowrap" }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.automations.length === 0 ? (
                <tr>
                  <td colSpan={8} style={{ padding: 20, textAlign: "center", color: color.ink60 }}>
                    No automations created yet.
                  </td>
                </tr>
              ) : (
                data.automations.map((a) => {
                  const pType = a.primaryType ?? "Workflow";
                  const sw = TYPE_SWATCH[pType] ?? color.sand;
                  const failCount = a.failed ?? 0;
                  const queuedInactive = a.queuedInactive ?? 0;
                  const isActive = a.status === "active";
                  return (
                    <tr
                      key={a.id}
                      onClick={() => navigate(`/automations/${a.id}/editor`)}
                      style={{ borderBottom: `1.5px solid ${color.rule}`, cursor: "pointer" }}
                    >
                      <td style={{ padding: "10px 12px", position: "sticky", left: 0, background: color.white, minWidth: 200 }}>
                        <div style={{ fontWeight: 700, color: color.ink }}>{a.name}</div>
                        <div style={{ display: "inline-flex", alignItems: "center", gap: 5, marginTop: 2, fontFamily: font.mono, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}>
                          <ColorSwatch bg={sw} />
                          {pType}
                        </div>
                      </td>
                      <td style={{ padding: "10px 12px", fontFamily: font.mono, fontSize: 11, textTransform: "uppercase", color: color.ink60 }}>
                        {a.status}
                      </td>
                      <td style={{ padding: "10px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: a.enrolled > 0 ? color.ink : color.ink60 }}>
                        {a.enrolled.toLocaleString()}
                      </td>
                      <td style={{ padding: "10px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: color.ink60 }}>
                        {isActive ? (a.running ?? 0).toLocaleString() : queuedInactive > 0 ? `${queuedInactive.toLocaleString()} (${a.status})` : "0"}
                      </td>
                      <td style={{ padding: "10px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: a.completed > 0 ? color.ink : color.ink60 }}>
                        {a.completed.toLocaleString()}
                      </td>
                      <td style={{ padding: "10px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", fontWeight: 700, color: (a.completionRatePct ?? 0) > 0 ? textColor.green : color.ink60 }}>
                        {a.completionRatePct ?? 0}%
                      </td>
                      <td style={{ padding: "10px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: (a.stepsExecuted ?? 0) > 0 ? color.ink : color.ink60 }}>
                        {(a.stepsExecuted ?? 0).toLocaleString()}
                      </td>
                      <td style={{ padding: "10px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", fontWeight: failCount > 0 ? 700 : 400, color: failCount > 0 ? textColor.pink : color.ink60 }}>
                        {failCount.toLocaleString()}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Per-Node Reliability Table */}
      {activeTab === "nodes" && (
        <div key="nodes" className="neo-tab-enter" style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, overflowX: "auto" }}>
          <div style={{ padding: "12px 16px", borderBottom: `2.5px solid ${color.ink}`, display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <span style={{ fontFamily: font.head, fontSize: 15, color: color.ink }}>NODE RELIABILITY</span>
            <span style={{ fontFamily: font.body, fontSize: 11.5, color: color.ink60 }}>
              Active Success % excludes skipped runs.
            </span>
          </div>
          <table style={{ width: "100%", minWidth: 720, borderCollapse: "collapse", fontFamily: font.body, fontSize: 12.5 }}>
            <thead>
              <tr style={{ background: color.sand, borderBottom: `2px solid ${color.ink}`, textAlign: "left" }}>
                {["Node", "Category", "Runs", "Enriched", "Skipped", "Failed", "Active Success %"].map((h) => (
                  <th key={h} scope="col" style={{ padding: "9px 12px", fontSize: 11, letterSpacing: "0.4px", textTransform: "uppercase", color: color.ink, whiteSpace: "nowrap" }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {nodePerformance.length === 0 ? (
                <tr>
                  <td colSpan={7} style={{ padding: 20, textAlign: "center", color: color.ink60 }}>
                    No node executions logged yet.
                  </td>
                </tr>
              ) : (
                nodePerformance.map((n) => {
                  const sw = CATEGORY_COLORS[n.category] ?? color.sand;
                  const activeRate = n.activeSuccessRatePct !== undefined ? n.activeSuccessRatePct : n.successRatePct;
                  return (
                    <tr key={n.nodeType} style={{ borderBottom: `1.5px solid ${color.rule}` }}>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontWeight: 700, textTransform: "uppercase", fontSize: 11.5, color: color.ink, position: "sticky", left: 0, background: color.white, whiteSpace: "nowrap" }}>
                        {formatNodeType(n.nodeType)}
                      </td>
                      <td style={{ padding: "9px 12px" }}>
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: color.ink60 }}>
                          <ColorSwatch bg={sw} />
                          {n.categoryLabel}
                        </span>
                      </td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: n.runs > 0 ? color.ink : color.ink60 }}>{n.runs.toLocaleString()}</td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: n.enriched > 0 ? color.ink : color.ink60 }}>{n.enriched.toLocaleString()}</td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: n.skipped > 0 ? color.ink : color.ink60 }}>
                        {n.skipped.toLocaleString()}
                        {n.skipped > 0 && n.skippedPct !== undefined ? ` (${n.skippedPct}%)` : ""}
                      </td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", fontWeight: n.failed > 0 ? 700 : 400, color: n.failed > 0 ? textColor.pink : color.ink60 }}>
                        {n.failed.toLocaleString()}
                      </td>
                      <td
                        style={{
                          padding: "9px 12px",
                          fontFamily: font.mono,
                          fontVariantNumeric: "tabular-nums",
                          fontWeight: 700,
                          color:
                            activeRate === null
                              ? color.ink60
                              : activeRate >= 90
                                ? textColor.green
                                : activeRate >= 70
                                  ? color.ink
                                  : textColor.pink,
                        }}
                      >
                        {activeRate === null ? "— (all skipped)" : `${activeRate}%`}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Email & Outreach Tab */}
      {activeTab === "outreach" && hasOutreachData && (
        <div key="outreach" className="neo-tab-enter" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 12 }}>
            <KpiCard label="Emails Sent" value={ov.totalSent.toLocaleString()} accent={color.yellow} />
            <KpiCard label="Replies" value={`${ov.totalReplied.toLocaleString()} (${ov.replyRatePct}%)`} accent={color.green} />
            <KpiCard label="Bounced" value={`${ov.totalBounced.toLocaleString()} (${ov.bounceRatePct}%)`} accent={ov.totalBounced > 0 ? color.pink : color.rule} />
          </div>

          {data.abVariants.length > 0 && (
            <div style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, padding: 18 }}>
              <div style={{ fontFamily: font.head, fontSize: 15, color: color.ink, marginBottom: 12 }}>A/B SPLIT TEST</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 12 }}>
                {data.abVariants.map((v) => (
                  <div
                    key={v.variant}
                    style={{
                      border: `3px solid ${color.ink}`,
                      borderTop: `6px solid ${v.variant === "A" ? color.blue : color.orange}`,
                      background: color.bg,
                      color: color.ink,
                      padding: 14,
                    }}
                  >
                    <div style={{ fontFamily: font.head, fontSize: 16 }}>VARIANT {v.variant}</div>
                    <div style={{ fontFamily: font.mono, fontSize: 12, marginTop: 6, fontVariantNumeric: "tabular-nums" }}>
                      Enrolled <strong>{v.enrolled.toLocaleString()}</strong> · Sent <strong>{v.sent.toLocaleString()}</strong>
                    </div>
                    <div style={{ fontFamily: font.mono, fontSize: 12, marginTop: 2, fontVariantNumeric: "tabular-nums" }}>
                      Reply <strong>{v.replyRatePct}%</strong> ({v.replied.toLocaleString()}) · Bounce <strong>{v.bounceRatePct}%</strong> ({v.bounced.toLocaleString()})
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {data.accounts.length > 0 && (
            <div style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, overflowX: "auto" }}>
              <div style={{ padding: "12px 16px", borderBottom: `2.5px solid ${color.ink}`, fontFamily: font.head, fontSize: 15, color: color.ink }}>
                SENDER ACCOUNTS ({data.accounts.length})
              </div>
              <table style={{ width: "100%", minWidth: 760, borderCollapse: "collapse", fontFamily: font.body, fontSize: 12.5 }}>
                <thead>
                  <tr style={{ background: color.sand, borderBottom: `2px solid ${color.ink}`, textAlign: "left" }}>
                    {["Account", "Status", "Today / Cap", "Warmup", "Sent", "Reply %", "Bounce %", "Note"].map((h) => (
                      <th key={h} scope="col" style={{ padding: "9px 12px", fontSize: 11, letterSpacing: "0.4px", textTransform: "uppercase", color: color.ink, whiteSpace: "nowrap" }}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.accounts.map((acc) => (
                    <tr key={acc.id} style={{ borderBottom: `1.5px solid ${color.rule}` }}>
                      <td style={{ padding: "9px 12px", position: "sticky", left: 0, background: color.white, minWidth: 190 }}>
                        <strong style={{ color: color.ink }}>{acc.label}</strong>
                        <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60, overflowWrap: "anywhere" }}>{acc.emailAddress}</div>
                      </td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontSize: 11, textTransform: "uppercase", color: color.ink60 }}>{acc.status}</td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: color.ink }}>
                        {acc.sentToday.toLocaleString()} / {acc.effectiveDailyLimit.toLocaleString()}
                      </td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                        {acc.warmupEnabled ? `ON (→${acc.dailySendLimit.toLocaleString()})` : "Off"}
                      </td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: color.ink }}>{acc.totalSent.toLocaleString()}</td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", color: color.ink }}>{acc.replyRatePct}%</td>
                      <td style={{ padding: "9px 12px", fontFamily: font.mono, fontVariantNumeric: "tabular-nums", fontWeight: acc.bounceRatePct >= 5 ? 700 : 400, color: acc.bounceRatePct >= 5 ? textColor.pink : color.ink }}>
                        {acc.bounceRatePct}%
                      </td>
                      <td style={{ padding: "9px 12px", fontSize: 11, fontWeight: 600, color: textColor.pink }}>{acc.pausedReason || ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
