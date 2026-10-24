// System Health screen (Figma [SCREEN] system, SCREENLIST.md §19). "The
// honest version of a status page, for the operator running the box."
//
// Figma's mock shows 7 component tiles (incl. BROWSER POOL/OBJECT STORE) and
// a RUN SEED button. This app has neither a persistent browser pool
// (Playwright launches a fresh Chromium per scrape task) nor an object store
// (exports write to local disk) -- both tiles are omitted rather than faked.
// RUN SEED is omitted too: scripts/seed_geo.py is a multi-minute, ~35MB-
// download job with no API-triggerable wrapper. See backend/app/api/routers
// /system.py for the full reasoning. Geo seed counts are real, live reads.
//
// Bug fix applied from SCREENLIST.md: the empty state only replaces the
// queue/workers/geo-seed panels (which genuinely have no history yet) --
// component status tiles stay visible and real, since they check live infra
// health independent of whether any job has ever run. Figma's own empty
// frame kept them fully populated with fake incident data while claiming
// "no monitoring data" elsewhere; this scopes the empty state correctly
// instead of repeating that mismatch.

import { useQuery } from "@tanstack/react-query";
import NeoButton from "../components/neo/NeoButton";
import { SkeletonCard } from "../components/neo/Skeleton";
import { api, ApiError } from "../api/client";
import { color, font, textColor } from "../theme/neobrutalist";
import type { ComponentStatus, SystemHealthResponse } from "../types";

const COMPONENT_LABELS: [keyof SystemHealthResponse["components"], string, string][] = [
  ["api", "API", "Serves the web UI and REST endpoints."],
  ["appDb", "APP DB", "Stores jobs, leads, settings, and users."],
  ["geoDb", "GEO DB", "Provides countries, states, cities, and ZIP codes."],
  ["redis", "REDIS", "Coordinates job queues — when down, new jobs cannot dispatch."],
  ["celeryWorkers", "CELERY WORKERS", "Executes scrapes — when down, jobs stay queued or stalled."],
];

const QUEUE_DESCRIPTIONS: Record<string, string> = {
  Queued: "Created, not yet picked up",
  Dispatched: "Handed off to a worker",
  Running: "Actively scraping now",
  Waiting: "Held behind concurrency limit",
};

function ComponentTile({ label, impact, status }: { label: string; impact: string; status: ComponentStatus }) {
  const up = status.status === "up";
  return (
    <div style={{ background: color.white, border: `3px solid ${up ? color.ink : color.pink}`, padding: 14, display: "flex", flexDirection: "column", gap: 6, flex: "1 1 200px", minWidth: 0, boxSizing: "border-box" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 12, letterSpacing: "0.24px", color: color.ink }}>{label}</span>
        <div style={{ flex: 1 }} />
        <span
          aria-hidden="true"
          style={{ width: 10, height: 10, borderRadius: "50%", background: up ? color.green : color.pink, border: `1.5px solid ${color.ink}`, display: "inline-block", flexShrink: 0 }}
        />
      </div>
      <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: up ? textColor.green : textColor.pink }}>
        {up ? "● UP" : "✕ DOWN"}
      </span>
      <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60, lineHeight: 1.35 }}>
        {impact}
      </span>
      {status.error && (
        <details style={{ marginTop: 2 }}>
          <summary style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, cursor: "pointer" }}>
            Technical details
          </summary>
          <code style={{ display: "block", marginTop: 4, fontFamily: font.mono, fontSize: 11, color: textColor.pink, wordBreak: "break-word", background: color.sand, padding: 6 }}>
            {status.error}
          </code>
        </details>
      )}
    </div>
  );
}

function StatTile({ label, value, description }: { label: string; value: number; description?: string }) {
  return (
    <div style={{ background: color.white, border: `3px solid ${color.ink}`, boxShadow: `6px 6px 0px 0px ${color.ink}`, padding: 16, display: "flex", flexDirection: "column", gap: 6, flex: "1 1 180px", minWidth: 0, boxSizing: "border-box" }}>
      <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, letterSpacing: "0.33px", textTransform: "uppercase", color: color.ink }}>{label}</span>
      <span style={{ fontFamily: font.head, fontSize: 28, color: color.ink, fontVariantNumeric: "tabular-nums" }}>{value}</span>
      {description && (
        <span style={{ fontFamily: font.body, fontSize: 11.5, color: color.ink60 }}>{description}</span>
      )}
    </div>
  );
}

function WorkerTable({ workers }: { workers: SystemHealthResponse["workers"] }) {
  if (workers.length === 0) {
    return (
      <div style={{ background: color.white, border: `3px solid ${color.ink}`, padding: 24, maxWidth: 750 }}>
        <span style={{ fontFamily: font.body, fontSize: 13, color: color.ink60 }}>No workers responded.</span>
      </div>
    );
  }
  return (
    <>
      <div className="neo-responsive-table" style={{ background: color.white, border: `3px solid ${color.ink}`, maxWidth: 750, overflowX: "auto" }}>
        <div style={{ display: "flex", background: color.sand, borderBottom: `3px solid ${color.ink}`, height: 36 }}>
          {[["HOSTNAME", 220], ["ACTIVE TASKS", 130], ["LAST HEARTBEAT", 160], ["STATUS", 110]].map(([h, w]) => (
            <div key={h as string} style={{ display: "flex", alignItems: "center", padding: "0 12px", width: w as number, flexShrink: 0 }}>
              <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, letterSpacing: "0.2px", color: color.ink }}>{h}</span>
            </div>
          ))}
        </div>
        {workers.map((w, i) => (
          <div
            key={w.hostname}
            className="neo-row-enter"
            style={{ display: "flex", height: 40, borderBottom: `3px solid ${color.rule}`, alignItems: "center", ["--neo-delay" as string]: `${Math.min(i, 12) * 24}ms` }}
          >
            <div style={{ padding: "0 12px", width: 220, flexShrink: 0 }}>
              <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink }}>{w.hostname}</span>
            </div>
            <div style={{ padding: "0 12px", width: 130, flexShrink: 0 }}>
              <span style={{ fontFamily: font.body, fontWeight: 500, fontSize: 12, color: color.ink }}>{w.activeTasks}</span>
            </div>
            <div style={{ padding: "0 12px", width: 160, flexShrink: 0 }}>
              <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink }}>
                {new Date(w.lastHeartbeat).toLocaleTimeString()}
              </span>
            </div>
            <div style={{ padding: "0 12px", width: 110, flexShrink: 0 }}>
              <span
                style={{
                  display: "inline-flex", alignItems: "center", padding: "3px 8px",
                  border: `2px solid ${color.ink}`, background: w.online ? color.green : color.pink,
                  fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.onAccent, whiteSpace: "nowrap",
                }}
              >
                {w.online ? "✓ ONLINE" : "✕ UNRESPONSIVE"}
              </span>
            </div>
          </div>
        ))}
      </div>

      <div className="neo-responsive-cards">
        {workers.map((w, i) => (
          <div
            key={w.hostname}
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
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <span style={{ fontFamily: font.mono, fontWeight: 700, fontSize: 12.5, color: color.ink }}>
                {w.hostname}
              </span>
              <span
                style={{
                  display: "inline-flex", alignItems: "center", padding: "2px 6px",
                  border: `2px solid ${color.ink}`, background: w.online ? color.green : color.pink,
                  fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.onAccent, whiteSpace: "nowrap",
                }}
              >
                {w.online ? "✓ ONLINE" : "✕ UNRESPONSIVE"}
              </span>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
              <span>Active tasks: <strong style={{ color: color.ink, fontFamily: font.mono }}>{w.activeTasks}</strong></span>
              <span>Heartbeat: {new Date(w.lastHeartbeat).toLocaleTimeString()}</span>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}

function GeoSeedPanel({ geoSeed }: { geoSeed: SystemHealthResponse["geoSeed"] }) {
  const rows: [string, number][] = [
    ["countries", geoSeed.countries],
    ["states", geoSeed.states],
    ["cities", geoSeed.cities],
    ["postal_codes", geoSeed.postalCodes],
  ];
  return (
    <div style={{ background: color.white, border: `3px solid ${color.ink}`, padding: 14, display: "flex", flexDirection: "column", gap: 8, width: "min(352px, 100%)", boxSizing: "border-box" }}>
      {rows.map(([label, count]) => (
        <div key={label} style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontFamily: font.mono, fontSize: 12, color: color.ink }}>{label}</span>
          <div style={{ flex: 1 }} />
          <span style={{ fontFamily: font.mono, fontSize: 12, color: count > 0 ? textColor.green : color.ink60 }}>
            {count.toLocaleString()}
          </span>
        </div>
      ))}
    </div>
  );
}

function VersionPanel({ version }: { version: SystemHealthResponse["version"] }) {
  const rows: [string, string][] = [
    ["API", version.api],
    ["Playwright", version.playwright],
  ];
  return (
    <div style={{ background: color.white, border: `3px solid ${color.ink}`, padding: 14, display: "flex", flexDirection: "column", gap: 6, width: "min(352px, 100%)", boxSizing: "border-box" }}>
      {rows.map(([label, value]) => (
        <div key={label} style={{ display: "flex", alignItems: "flex-start", gap: 8 }}>
          <span style={{ fontFamily: font.body, fontWeight: 500, fontSize: 12, color: color.ink60 }}>{label}</span>
          <div style={{ flex: 1 }} />
          <span style={{ fontFamily: font.mono, fontSize: 12, color: color.ink }}>{value}</span>
        </div>
      ))}
    </div>
  );
}

function TilesSkeleton() {
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 14, maxWidth: 1020 }}>
      {Array.from({ length: 5 }, (_, i) => (
        <div key={i} style={{ width: 240 }}>
          <SkeletonCard height={108} />
        </div>
      ))}
    </div>
  );
}

export default function System() {
  const query = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.get<SystemHealthResponse>("/api/system/"),
    // Live infra status goes stale fast -- refetch periodically rather than
    // once on mount, same reasoning as Dashboard's recent-jobs polling.
    refetchInterval: 10_000,
  });

  const data = query.data;
  const hasHistory = !!data && (
    data.queueDepth.queued > 0 || data.queueDepth.dispatched > 0 ||
    data.queueDepth.running > 0 || data.queueDepth.waiting > 0 ||
    data.workers.length > 0 ||
    data.geoSeed.countries > 0 || data.geoSeed.states > 0 ||
    data.geoSeed.cities > 0 || data.geoSeed.postalCodes > 0
  );

  return (
    <div>
      <div className="neo-responsive-header" style={{ marginBottom: 24, display: "flex", justifyContent: "space-between", alignItems: "flex-end", gap: 12, flexWrap: "wrap" }}>
        <div>
          <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 28, color: color.ink }}>SYSTEM HEALTH</h1>
          <p style={{ margin: "4px 0 0", fontFamily: font.body, fontWeight: 500, fontSize: 13.5, color: color.ink60 }}>
            Live infrastructure status, queue definitions, and worker availability.
          </p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          {query.dataUpdatedAt > 0 && (
            <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
              Last checked {new Date(query.dataUpdatedAt).toLocaleTimeString()}
            </span>
          )}
          <NeoButton variant="secondary" size="sm" loading={query.isFetching} onClick={() => query.refetch()}>
            Refresh
          </NeoButton>
        </div>
      </div>

      {query.isLoading && <TilesSkeleton />}

      {query.isError && (
        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 16, padding: "48px 0" }}>
          <div style={{ width: 64, height: 64, background: color.pink, border: `3px solid ${color.ink}`, transform: "rotate(6deg)" }} />
          <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink }}>SYSTEM HEALTH CHECK FAILED</h2>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 13, color: color.ink60, textAlign: "center", maxWidth: 400 }}>
            The monitoring API did not respond. Component status could not be verified.
          </p>
          <p style={{ margin: 0, fontFamily: font.mono, fontSize: 12, color: color.ink60 }}>
            {query.error instanceof ApiError ? query.error.message : "ERR_HEALTHCHECK_TIMEOUT"}
          </p>
          <NeoButton variant="destructive" onClick={() => query.refetch()}>
            Retry
          </NeoButton>
        </div>
      )}

      {data && (
        <>
          <div className="neo-responsive-stats" style={{ display: "flex", flexWrap: "wrap", gap: 14, marginBottom: 24, maxWidth: 1126 }}>
            {COMPONENT_LABELS.map(([key, label, impact]) => (
              <ComponentTile key={key} label={label} impact={impact} status={data.components[key]} />
            ))}
          </div>

          {!hasHistory ? (
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 16, padding: "48px 0" }}>
              <div style={{ width: 64, height: 64, background: color.yellow, border: `3px solid ${color.ink}`, transform: "rotate(6deg)" }} />
              <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink }}>NO MONITORING DATA YET</h2>
              <p style={{ margin: 0, fontFamily: font.body, fontSize: 13, color: color.ink60, textAlign: "center", maxWidth: 420 }}>
                Queue depth, worker activity, and geo seed status will appear once jobs start running.
              </p>
              <NeoButton variant="primary" onClick={() => (window.location.href = "/scraper")}>
                Open Scraper
              </NeoButton>
            </div>
          ) : (
            <>
              <p style={{ margin: "0 0 12px", fontFamily: font.body, fontWeight: 700, fontSize: 14, letterSpacing: "0.28px", color: color.ink }}>
                QUEUE DEPTH
              </p>
              <div className="neo-responsive-stats" style={{ display: "flex", flexWrap: "wrap", gap: 14, marginBottom: 24, maxWidth: 1126 }}>
                <StatTile label="Queued" value={data.queueDepth.queued} description={QUEUE_DESCRIPTIONS.Queued} />
                <StatTile label="Dispatched" value={data.queueDepth.dispatched} description={QUEUE_DESCRIPTIONS.Dispatched} />
                <StatTile label="Running" value={data.queueDepth.running} description={QUEUE_DESCRIPTIONS.Running} />
                <StatTile label="Waiting" value={data.queueDepth.waiting} description={QUEUE_DESCRIPTIONS.Waiting} />
              </div>

              <div className="neo-responsive-row" style={{ display: "flex", gap: 24, alignItems: "flex-start" }}>
                <div>
                  <p style={{ margin: "0 0 12px", fontFamily: font.body, fontWeight: 700, fontSize: 14, letterSpacing: "0.28px", color: color.ink }}>
                    WORKERS
                  </p>
                  <WorkerTable workers={data.workers} />
                </div>

                <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
                  <div>
                    <p style={{ margin: "0 0 12px", fontFamily: font.body, fontWeight: 700, fontSize: 14, letterSpacing: "0.28px", color: color.ink }}>
                      GEO SEED STATUS
                    </p>
                    <GeoSeedPanel geoSeed={data.geoSeed} />
                  </div>
                  <div>
                    <p style={{ margin: "0 0 12px", fontFamily: font.body, fontWeight: 700, fontSize: 14, letterSpacing: "0.28px", color: color.ink }}>
                      VERSION
                    </p>
                    <VersionPanel version={data.version} />
                  </div>
                </div>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
