// Dashboard screen — focused overview of scraping metrics, quick actions,
// live/recent job status, activity, and system logs. Job creation (keywords,
// areas, enrichment, launch) and full job monitoring live in Scraper (/scraper).

import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import TravelExploreOutlinedIcon from "@mui/icons-material/TravelExploreOutlined";
import PlayCircleOutlineIcon from "@mui/icons-material/PlayCircleOutline";
import DescriptionIcon from "@mui/icons-material/Description";
import ScheduleIcon from "@mui/icons-material/Schedule";
import LayersIcon from "@mui/icons-material/Layers";
import DnsIcon from "@mui/icons-material/Dns";
import type { SvgIconComponent } from "@mui/icons-material";
import { api } from "../api/client";
import NeoButton from "../components/neo/NeoButton";
import NeoProgress from "../components/neo/NeoProgress";
import NeoStatusBadge from "../components/neo/NeoStatusBadge";
import InlineWarning from "../components/neo/InlineWarning";
import SystemLogPanel from "../components/SystemLogPanel";
import { useSystemLogSocket } from "../hooks/useSystemLogSocket";
import { useJobDraft } from "../state/JobDraftContext";
import { color, font, textColor } from "../theme/neobrutalist";
import type { ActivityEntry, Job, JobStats, Page, ProxyStats, SystemHealthResponse } from "../types";

const LIVE_STATUSES = new Set(["queued", "running", "paused"]);

function timeAgo(iso: string): string {
  const diffMs = Date.now() - new Date(iso).getTime();
  const minutes = Math.floor(diffMs / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

function PageHeader() {
  const navigate = useNavigate();
  return (
    <div
      className="neo-responsive-header"
      style={{
        display: "flex",
        justifyContent: "space-between",
        alignItems: "flex-start",
        gap: 16,
        marginBottom: 24,
      }}
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 28, color: color.ink }}>DASHBOARD</h1>
        <p style={{ margin: 0, fontFamily: font.body, fontSize: 13.5, color: color.ink60 }}>
          Overview of scraping metrics, quick actions, and live activity.
        </p>
      </div>
      <NeoButton variant="primary" size="sm" onClick={() => navigate("/scraper")}>
        + New scrape job
      </NeoButton>
    </div>
  );
}

function Panel({
  title,
  action,
  children,
}: {
  title: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div
      style={{
        background: color.white,
        border: `3px solid ${color.ink}`,
        boxShadow: `6px 6px 0px 0px ${color.ink}`,
        padding: 20,
        display: "flex",
        flexDirection: "column",
        gap: 16,
        marginBottom: 24,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 14, letterSpacing: "0.28px", textTransform: "uppercase", color: color.ink }}>
          {title}
        </p>
        {action}
      </div>
      {children}
    </div>
  );
}

const TILE_FILLS = [color.yellow, color.green, color.pink, color.blue] as const;

function StatTile({ label, value, sublabel, fill }: { label: string; value: string; sublabel?: string; fill: string }) {
  return (
    <div
      style={{
        flex: 1,
        background: fill,
        border: `3px solid ${color.ink}`,
        boxShadow: `6px 6px 0px 0px ${color.ink}`,
        padding: 16,
        display: "flex",
        flexDirection: "column",
        gap: 6,
        color: color.onAccent,
        boxSizing: "border-box",
      }}
    >
      <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 11, letterSpacing: "0.33px", textTransform: "uppercase" }}>
        {label}
      </p>
      <p style={{ margin: 0, fontFamily: font.head, fontSize: 28, lineHeight: 1.1, fontVariantNumeric: "tabular-nums" }}>{value}</p>
      {sublabel && (
        <p style={{ margin: 0, fontFamily: font.body, fontWeight: 600, fontSize: 11, color: color.onAccentMuted }}>
          {sublabel}
        </p>
      )}
    </div>
  );
}

function StatRow({
  stats,
  proxyStats,
  totalJobs,
}: {
  stats: JobStats;
  proxyStats?: ProxyStats;
  totalJobs: number;
}) {
  const tiles = [
    {
      label: "JOBS RUNNING",
      value: String(stats.jobsRunning),
      sublabel: totalJobs > 0 ? `${totalJobs} total recent` : "No jobs yet",
    },
    {
      label: "PLACES SCRAPED TODAY",
      value: stats.placesScrapedToday.toLocaleString(),
      sublabel: "Listings collected today",
    },
    {
      label: "LEADS WITH EMAIL TODAY",
      value: stats.leadsWithEmailPct === null ? "—" : `${stats.leadsWithEmailPct}%`,
      sublabel: stats.leadsWithEmailPct === null ? "Waiting for results" : "Enrichment hit rate",
    },
    {
      label: "PROXY POOL HEALTHY",
      value: !proxyStats || proxyStats.total === 0 ? "—" : `${proxyStats.healthy}/${proxyStats.total}`,
      sublabel: !proxyStats || proxyStats.total === 0 ? "No proxies configured" : "Active pool status",
    },
  ];
  return (
    <div
      className="neo-responsive-stats"
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
        gap: 16,
        width: "100%",
        marginBottom: 24,
      }}
    >
      {tiles.map((tile, i) => (
        <StatTile key={tile.label} {...tile} fill={TILE_FILLS[i]} />
      ))}
    </div>
  );
}

function StatRowSkeleton() {
  return (
    <div className="neo-responsive-stats" style={{ display: "flex", gap: 16, width: "100%", marginBottom: 24 }}>
      {[0, 1, 2, 3].map((i) => (
        <div
          key={i}
          className="neo-skeleton"
          style={{ flex: 1, border: `3px solid ${color.rule}`, boxShadow: `6px 6px 0px 0px ${color.ink}`, height: 96 }}
        />
      ))}
    </div>
  );
}

interface QuickAction {
  title: string;
  description: string;
  to: string;
  icon: SvgIconComponent;
  accent?: string;
  badge?: string;
}

function QuickActions({ runningCount, draftTargets }: { runningCount: number; draftTargets: number }) {
  const navigate = useNavigate();
  const actions: QuickAction[] = [
    {
      title: "New Scrape Job",
      description: draftTargets > 0 ? `${draftTargets.toLocaleString()} target(s) in draft` : "Build keywords, areas & launch",
      to: "/scraper",
      icon: TravelExploreOutlinedIcon,
      accent: color.yellow,
      badge: draftTargets > 0 ? "Draft ready" : undefined,
    },
    {
      title: "Running Jobs",
      description: runningCount > 0 ? "Monitor, pause or inspect live runs" : "Review recent scrape history",
      to: "/scraper#jobs",
      icon: PlayCircleOutlineIcon,
      accent: runningCount > 0 ? color.green : color.sand,
      badge: runningCount > 0 ? `${runningCount} active` : undefined,
    },
    {
      title: "Job Templates",
      description: "Re-run saved search configurations",
      to: "/templates",
      icon: DescriptionIcon,
    },
    {
      title: "Schedules",
      description: "Automate recurring scrape runs",
      to: "/schedules",
      icon: ScheduleIcon,
    },
    {
      title: "All Leads",
      description: "Browse, filter & export lead sets",
      to: "/lead-sets",
      icon: LayersIcon,
    },
    {
      title: "Proxies",
      description: "Manage rotating proxy pools",
      to: "/proxies",
      icon: DnsIcon,
    },
  ];

  return (
    <Panel title="Quick actions">
      <div
        className="neo-responsive-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
          gap: 12,
        }}
      >
        {actions.map((action) => {
          const Icon = action.icon;
          const highlighted = action.accent === color.yellow || action.accent === color.green;
          return (
            <button
              key={action.title}
              type="button"
              onClick={() => navigate(action.to)}
              className="neo-btn-liftable"
              style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "flex-start",
                gap: 8,
                padding: 14,
                border: `3px solid ${color.ink}`,
                background: action.accent ?? color.bg,
                boxShadow: `3px 3px 0px 0px ${color.ink}`,
                ["--neo-shadow-hover" as string]: `4px 4px 0px 0px ${color.ink}`,
                ["--neo-press-x" as string]: "3px",
                ["--neo-press-y" as string]: "3px",
                color: highlighted ? color.onAccent : color.ink,
                cursor: "pointer",
                textAlign: "left",
                width: "100%",
                boxSizing: "border-box",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", width: "100%", gap: 8 }}>
                <Icon sx={{ fontSize: 20, color: highlighted ? color.onAccent : color.ink }} />
                {action.badge && (
                  <span
                    style={{
                      border: `2px solid ${color.ink}`,
                      background: color.white,
                      color: color.ink,
                      padding: "1px 6px",
                      fontFamily: font.body,
                      fontWeight: 700,
                      fontSize: 11,
                      letterSpacing: "0.3px",
                      textTransform: "uppercase",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {action.badge}
                  </span>
                )}
              </div>
              <div style={{ minWidth: 0 }}>
                <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 13, textTransform: "uppercase", letterSpacing: "0.26px" }}>
                  {action.title}
                </p>
                <p style={{ margin: "2px 0 0", fontFamily: font.body, fontSize: 12, color: highlighted ? color.onAccentMuted : color.ink60 }}>
                  {action.description}
                </p>
              </div>
            </button>
          );
        })}
      </div>
    </Panel>
  );
}

const TABLE_HEADERS = ["JOB", "SOURCE", "STATUS", "PROGRESS", "CREATED", "LEADS", "ACTIONS"];

function RecentJobsSnapshot({ jobs, workersUnreachable }: { jobs: Job[]; workersUnreachable: boolean }) {
  const navigate = useNavigate();
  // Prioritize live jobs first, then most recent, capped at 5 rows for a clean overview.
  const ordered = [...jobs].sort((a, b) => {
    const aLive = LIVE_STATUSES.has(a.status) ? 0 : 1;
    const bLive = LIVE_STATUSES.has(b.status) ? 0 : 1;
    if (aLive !== bLive) return aLive - bLive;
    return new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime();
  });
  const shown = ordered.slice(0, 5);

  if (shown.length === 0) {
    return (
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 14, padding: 36 }}>
        <div style={{ transform: "rotate(6deg)" }}>
          <div style={{ width: 52, height: 52, background: color.yellow, border: `3px solid ${color.ink}` }} />
        </div>
        <p style={{ margin: 0, fontFamily: font.head, fontSize: 22, color: color.ink, textAlign: "center" }}>NO JOBS YET</p>
        <p style={{ margin: 0, fontFamily: font.body, fontSize: 13, color: color.ink60, textAlign: "center", maxWidth: 380 }}>
          Open the Scraper wizard to configure keywords, areas, and launch your first job.
        </p>
        <NeoButton variant="primary" size="sm" onClick={() => navigate("/scraper")}>
          Launch first job
        </NeoButton>
      </div>
    );
  }

  return (
    <div style={{ width: "100%" }}>
      <div className="neo-responsive-table" style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse", minWidth: 720 }}>
          <thead>
            <tr style={{ background: color.sand, borderBottom: `3px solid ${color.ink}` }}>
              {TABLE_HEADERS.map((h) => (
                <th
                  key={h}
                  scope="col"
                  style={{
                    textAlign: h === "LEADS" || h === "ACTIONS" ? "right" : "left",
                    padding: "0 12px",
                    height: 36,
                    fontFamily: font.body,
                    fontWeight: 700,
                    fontSize: 11,
                    letterSpacing: "0.3675px",
                    textTransform: "uppercase",
                    color: color.ink,
                  }}
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((job, i) => {
              const stalled =
                job.status === "running" &&
                Math.round(job.progressPct ?? 0) === 0 &&
                (workersUnreachable || Date.now() - new Date(job.createdAt).getTime() > 5 * 60_000);
              return (
                <tr
                  key={job.id}
                  className="neo-row-enter"
                  style={{ borderBottom: `2px solid ${color.rule}`, minHeight: 40, ["--neo-delay" as string]: `${Math.min(i, 12) * 24}ms` }}
                >
                  <td style={{ padding: "8px 12px", fontFamily: font.body, fontSize: 12, color: color.ink, whiteSpace: "nowrap" }}>
                    <span style={{ fontFamily: font.mono, fontSize: 12, color: color.ink60, marginRight: 8 }}>
                      #{job.id.slice(0, 8)}
                    </span>
                    {job.name ?? (job.source === "bing" ? "Bing Maps" : "Google Maps")}
                  </td>
                  <td style={{ padding: "8px 12px", fontFamily: font.body, fontSize: 12, color: color.ink }}>
                    {job.source === "bing" ? "Bing" : "Google"}
                  </td>
                  <td style={{ padding: "8px 12px" }}>
                    <NeoStatusBadge status={job.status} />
                  </td>
                  <td style={{ padding: "8px 12px" }}>
                    <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                      <NeoProgress pct={job.progressPct ?? 0} showLabel={!(job.status === "done" && (job.progressPct ?? 0) < 100)} />
                      {stalled && (
                        <span style={{ fontFamily: font.body, fontSize: 11, fontWeight: 700, color: textColor.pink, whiteSpace: "nowrap" }}>
                          {workersUnreachable ? "Stalled — worker unreachable" : "Stalled — no progress yet"}
                        </span>
                      )}
                    </div>
                  </td>
                  <td style={{ padding: "8px 12px", fontFamily: font.mono, fontSize: 12, color: color.ink60, whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
                    {timeAgo(job.createdAt)}
                  </td>
                  <td style={{ padding: "8px 12px", textAlign: "right", fontFamily: font.mono, fontSize: 12, color: color.ink, fontVariantNumeric: "tabular-nums" }}>
                    {(job.leadsCount ?? 0).toLocaleString()}
                  </td>
                  <td style={{ padding: "8px 12px", textAlign: "right", whiteSpace: "nowrap" }}>
                    <NeoButton variant="ghost" size="sm" onClick={() => navigate(`/results/${job.id}`)}>
                      Results
                    </NeoButton>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="neo-responsive-cards">
        {shown.map((job, i) => (
          <div
            key={job.id}
            className="neo-row-enter"
            style={{
              border: `3px solid ${color.ink}`,
              background: color.white,
              padding: 12,
              display: "flex",
              flexDirection: "column",
              gap: 8,
              ["--neo-delay" as string]: `${Math.min(i, 12) * 24}ms`,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
              <div style={{ minWidth: 0 }}>
                <p style={{ margin: 0, fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>#{job.id.slice(0, 8)}</p>
                <p style={{ margin: "2px 0 0", fontFamily: font.body, fontWeight: 700, fontSize: 13.5, color: color.ink, wordBreak: "break-word" }}>
                  {job.name ?? (job.source === "bing" ? "Bing Maps" : "Google Maps")}
                </p>
              </div>
              <NeoStatusBadge status={job.status} />
            </div>
            <NeoProgress pct={job.progressPct ?? 0} showLabel={!(job.status === "done" && (job.progressPct ?? 0) < 100)} />
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
              <span>{job.source === "bing" ? "Bing" : "Google"} · {timeAgo(job.createdAt)}</span>
              <span style={{ fontFamily: font.mono, color: color.ink, fontVariantNumeric: "tabular-nums" }}>
                {(job.leadsCount ?? 0).toLocaleString()} leads
              </span>
            </div>
            <NeoButton variant="ghost" size="sm" onClick={() => navigate(`/results/${job.id}`)}>
              Results
            </NeoButton>
          </div>
        ))}
      </div>
    </div>
  );
}

function RecentJobsSkeleton() {
  return (
    <div style={{ width: "100%" }}>
      <div className="neo-skeleton" style={{ height: 36, borderBottom: `3px solid ${color.ink}` }} />
      {[0, 1, 2].map((i) => (
        <div key={i} className="neo-skeleton" style={{ height: 36, border: `3px solid ${color.rule}`, borderTop: "none", marginTop: -3 }} />
      ))}
    </div>
  );
}

const ACTIVITY_GLYPH: Record<string, { glyph: string; fill: string }> = {
  finished: { glyph: "✓", fill: textColor.green },
  failed: { glyph: "✕", fill: textColor.pink },
  started: { glyph: "●", fill: color.ink },
  cancelled: { glyph: "✕", fill: color.ink60 },
  paused: { glyph: "!", fill: textColor.orange },
};

const ACTIVITY_LABEL: Record<string, string> = {
  finished: "finished",
  failed: "failed",
  started: "started",
  cancelled: "cancelled",
  paused: "paused",
};

function ActivityStrip({ items }: { items: ActivityEntry[] }) {
  if (items.length === 0) {
    return (
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
        Nothing has happened yet — activity will show up here once your first job runs.
      </p>
    );
  }
  return (
    <div style={{ width: "100%" }}>
      {items.map((entry, i) => {
        const meta = ACTIVITY_GLYPH[entry.kind] ?? { glyph: "●", fill: color.ink };
        return (
          <div
            key={`${entry.jobId}-${entry.at}`}
            className="neo-row-enter"
            style={{
              display: "flex",
              alignItems: "center",
              gap: 12,
              padding: "8px 0",
              borderBottom: i === items.length - 1 ? "none" : `2px solid ${color.rule}`,
              ["--neo-delay" as string]: `${Math.min(i, 12) * 24}ms`,
            }}
          >
            <span style={{ width: 14, textAlign: "center", fontFamily: font.body, fontWeight: 700, fontSize: 12, color: meta.fill }}>
              {meta.glyph}
            </span>
            <span style={{ fontFamily: font.mono, fontSize: 12, color: color.ink60, whiteSpace: "nowrap" }}>
              {new Date(entry.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
            </span>
            <span style={{ flex: 1, fontFamily: font.body, fontSize: 13, color: color.ink }}>
              {entry.jobName ?? `Job #${entry.jobId.slice(0, 8)}`} {ACTIVITY_LABEL[entry.kind] ?? entry.kind}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function ActivitySkeleton() {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="neo-skeleton" style={{ height: 14, width: 400, maxWidth: "100%", border: `3px solid ${color.rule}` }} />
      ))}
    </div>
  );
}

const STATS_INVALIDATING_EVENTS = new Set([
  "job_done",
  "job_paused",
  "job_resumed",
  "job_cancelled",
  "target_started",
  "target_done",
  "target_error",
  "result",
]);

export default function Dashboard() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const draft = useJobDraft();

  const jobsQuery = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.get<Page<Job>>("/api/jobs/?page=1&page_size=50"),
    refetchInterval: (query) =>
      query.state.data?.items.some((job) => LIVE_STATUSES.has(job.status)) ? 3000 : false,
  });

  const statsQuery = useQuery({
    queryKey: ["jobs", "stats"],
    queryFn: () => api.get<JobStats>("/api/jobs/stats"),
    refetchInterval: 15000,
  });

  const activityQuery = useQuery({
    queryKey: ["jobs", "activity"],
    queryFn: () => api.get<{ items: ActivityEntry[] }>("/api/jobs/activity"),
    refetchInterval: 15000,
  });

  const proxyStatsQuery = useQuery({
    queryKey: ["proxies", "stats"],
    queryFn: () => api.get<ProxyStats>("/api/proxies/stats"),
    refetchInterval: 15000,
  });

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.get<SystemHealthResponse>("/api/system/"),
    refetchInterval: 15000,
  });

  const workersUnreachable =
    !!healthQuery.data &&
    (healthQuery.data.components.redis.status !== "up" ||
      healthQuery.data.components.celeryWorkers.status !== "up");

  const isLoading = jobsQuery.isLoading || statsQuery.isLoading || activityQuery.isLoading;
  const isError = jobsQuery.isError || statsQuery.isError || activityQuery.isError;

  const log = useSystemLogSocket(true);

  const latestEventType = log.entries[0]?.type;
  useEffect(() => {
    if (!latestEventType || !STATS_INVALIDATING_EVENTS.has(latestEventType)) return;
    queryClient.invalidateQueries({ queryKey: ["jobs", "stats"] });
    queryClient.invalidateQueries({ queryKey: ["jobs", "activity"] });
    queryClient.invalidateQueries({ queryKey: ["jobs"] });
  }, [latestEventType, queryClient]);

  const runningCount = statsQuery.data?.jobsRunning ?? 0;

  return (
    <div>
      <PageHeader />

      {workersUnreachable && (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            boxShadow: `4px 4px 0px 0px ${color.ink}`,
            background: color.pink,
            color: color.onAccent,
            padding: "12px 16px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
            marginBottom: 24,
          }}
        >
          <InlineWarning tone="onAccent" fontSize={12.5} fontWeight={700}>
            Background workers or Redis are unreachable — queued or running jobs cannot make progress right now.
          </InlineWarning>
          <NeoButton variant="secondary" size="sm" onClick={() => navigate("/system")}>
            Check System Health
          </NeoButton>
        </div>
      )}

      {isError ? (
        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 16, padding: 48, marginBottom: 24 }}>
          <div style={{ transform: "rotate(6deg)" }}>
            <div style={{ width: 64, height: 64, background: color.pink, border: `3px solid ${color.ink}` }} />
          </div>
          <p style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink, textAlign: "center" }}>
            COULD NOT LOAD DASHBOARD
          </p>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 13, color: color.ink60, textAlign: "center", maxWidth: 400 }}>
            The dashboard failed to load your job stats and recent activity. Your data is safe — this is a display issue.
          </p>
          <NeoButton
            variant="destructive"
            size="sm"
            onClick={() => {
              jobsQuery.refetch();
              statsQuery.refetch();
              activityQuery.refetch();
            }}
          >
            Retry
          </NeoButton>
        </div>
      ) : isLoading ? (
        <StatRowSkeleton />
      ) : (
        <StatRow
          stats={statsQuery.data!}
          proxyStats={proxyStatsQuery.data}
          totalJobs={jobsQuery.data?.items.length ?? 0}
        />
      )}

      <QuickActions runningCount={runningCount} draftTargets={draft.targetCount} />

      <Panel
        title="Live & recent jobs"
        action={
          <NeoButton variant="secondary" size="sm" onClick={() => navigate("/scraper#jobs")}>
            Open Scraper →
          </NeoButton>
        }
      >
        {isLoading ? (
          <RecentJobsSkeleton />
        ) : (
          <RecentJobsSnapshot jobs={jobsQuery.data?.items ?? []} workersUnreachable={workersUnreachable} />
        )}
      </Panel>

      <Panel title="Activity">
        {isLoading ? <ActivitySkeleton /> : <ActivityStrip items={activityQuery.data?.items ?? []} />}
      </Panel>

      <Panel title="System log">
        <SystemLogPanel entries={log.entries} connected={log.connected} />
      </Panel>
    </div>
  );
}
