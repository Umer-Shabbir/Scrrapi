// Unified Scraper screen (/scraper): consolidates the former Categories,
// Locations, and New Job Wizard pages into one 4-step workflow alongside a
// live running & recent jobs monitor with inline Pause/Resume/Cancel/Delete
// controls.

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import NeoButton from "../components/neo/NeoButton";
import NeoRadio from "../components/neo/NeoRadio";
import NeoCheckbox from "../components/neo/NeoCheckbox";
import NeoProgress from "../components/neo/NeoProgress";
import NeoStatusBadge from "../components/neo/NeoStatusBadge";
import InlineWarning from "../components/neo/InlineWarning";
import JobControls from "../components/JobControls";
import ZipCascadeSelect from "../components/ZipCascadeSelect";
import { useSystemLogSocket } from "../hooks/useSystemLogSocket";
import {
  KEYWORD_SEPARATORS,
  LOCATION_SEPARATORS,
  labelToLocation,
  useJobDraft,
  type QueueMode,
} from "../state/JobDraftContext";
import { color, font, textColor } from "../theme/neobrutalist";
import type {
  AppSettings,
  CategoryUpload,
  GeoOption,
  Job,
  LocationTarget,
  Page,
  SystemHealthResponse,
} from "../types";
import {
  BlockingBanner,
  CostPanel,
  FieldLabel,
  HelpText,
  StepPanel,
  Stepper,
  WizardFooter,
  estimateCost,
  type StepIndex,
} from "./wizard/WizardShared";

const PACKS_STORAGE_KEY = "keyword_packs";
const AREA_SETS_STORAGE_KEY = "area_sets";
const AREA_TABS = ["Cascade", "Radius", "Polygon", "Type an area"] as const;
type AreaTab = (typeof AREA_TABS)[number];

const LIVE_STATUSES = new Set(["queued", "running", "paused"]);
const FAILED_STATUSES = new Set(["failed", "cancelled"]);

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

interface KeywordPack {
  name: string;
  keywords: string[];
}

interface AreaSet {
  name: string;
  locations: LocationTarget[];
}

interface GeoRadiusItem {
  id: string;
  name: string;
  cityName?: string;
}

function loadPacks(): KeywordPack[] {
  try {
    const raw = localStorage.getItem(PACKS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function savePacks(packs: KeywordPack[]): void {
  localStorage.setItem(PACKS_STORAGE_KEY, JSON.stringify(packs));
}

function loadAreaSets(): AreaSet[] {
  try {
    const raw = localStorage.getItem(AREA_SETS_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveAreaSets(sets: AreaSet[]): void {
  localStorage.setItem(AREA_SETS_STORAGE_KEY, JSON.stringify(sets));
}

function timeAgo(iso: string): string {
  const diffMs = Date.now() - new Date(iso).getTime();
  const minutes = Math.floor(diffMs / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

function jobProgressNote(job: Job, workersUnreachable: boolean): { text: string; tone: "warn" | "muted" } | null {
  const pct = Math.round(job.progressPct ?? 0);
  if (job.status === "done" && pct < 100) {
    return { text: `Completed (partial ${pct}%)`, tone: "muted" };
  }
  if (job.status === "running" && pct === 0) {
    const ageMs = Date.now() - new Date(job.createdAt).getTime();
    if (workersUnreachable || ageMs > 5 * 60_000) {
      return {
        text: workersUnreachable ? "Stalled — worker unreachable" : "Stalled — no progress yet",
        tone: "warn",
      };
    }
    return { text: "Starting — waiting for first result", tone: "muted" };
  }
  if (job.status === "queued" && workersUnreachable) {
    return { text: "Queued — waiting for worker", tone: "warn" };
  }
  return null;
}

function SubCard({ title, action, children }: { title: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div
      style={{
        background: color.bg,
        border: `2px solid ${color.ink}`,
        padding: 16,
        display: "flex",
        flexDirection: "column",
        gap: 12,
        boxSizing: "border-box",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
        <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 12, letterSpacing: "0.36px", textTransform: "uppercase", color: color.ink }}>
          {title}
        </p>
        {action}
      </div>
      {children}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Step 1: Keywords (replaces standalone Categories page)
// ---------------------------------------------------------------------------

function StepKeywords() {
  const draft = useJobDraft();
  const [input, setInput] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [packs, setPacks] = useState<KeywordPack[]>(loadPacks);
  const fileInput = useRef<HTMLInputElement>(null);

  const suggestions = useQuery({
    queryKey: ["categories", "suggestions"],
    queryFn: () => api.get<string[]>("/api/categories/"),
    staleTime: Infinity,
  });

  const upload = useMutation({
    mutationFn: (file: File) => api.upload<CategoryUpload>("/api/categories/upload", file),
    onSuccess: (data) => {
      const added = draft.addKeywords(data.keywords);
      setError(null);
      const parts = [`Added ${added} of ${data.count} keyword(s)`];
      if (data.skipped) parts.push(`${data.skipped} skipped in file`);
      if (data.truncated) parts.push("file truncated at the row limit");
      setNotice(`${parts.join(" — ")}.`);
    },
    onError: (err: Error) => {
      setNotice(null);
      setError(err.message);
    },
  });

  function commitInput() {
    const parsed = input.split(KEYWORD_SEPARATORS);
    if (parsed.every((p) => !p.trim())) return;
    draft.addKeywords(parsed);
    setInput("");
  }

  function handleFile(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (file) upload.mutate(file);
    event.target.value = "";
  }

  function saveCurrentAsPack() {
    const name = window.prompt("Name this keyword pack:");
    if (!name?.trim()) return;
    const next = [...packs.filter((p) => p.name !== name.trim()), { name: name.trim(), keywords: [...draft.keywords] }];
    setPacks(next);
    savePacks(next);
  }

  function applyPack(pack: KeywordPack) {
    const added = draft.addKeywords(pack.keywords);
    setNotice(`Added ${added} of ${pack.keywords.length} keyword(s) from "${pack.name}".`);
  }

  function deletePack(name: string) {
    const next = packs.filter((p) => p.name !== name);
    setPacks(next);
    savePacks(next);
  }

  return (
    <StepPanel
      title="Keywords"
      copy="Type keywords, pick suggestions, upload a CSV, or reuse a saved pack. Comma, semicolon, and newline split entries."
    >
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <FieldLabel>Keywords ({draft.keywords.length})</FieldLabel>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {draft.keywords.length > 0 && (
              <NeoButton variant="ghost" size="sm" onClick={draft.clearKeywords}>
                Clear all
              </NeoButton>
            )}
            <NeoButton variant="secondary" size="sm" onClick={() => fileInput.current?.click()} disabled={upload.isPending}>
              {upload.isPending ? "Uploading…" : "Upload CSV"}
            </NeoButton>
            <input ref={fileInput} type="file" accept=".csv,.txt,.tsv" hidden onChange={handleFile} />
          </div>
        </div>
        <div
          style={{
            marginTop: 6,
            border: `3px solid ${color.ink}`,
            minHeight: 44,
            display: "flex",
            flexWrap: "wrap",
            gap: 6,
            alignItems: "center",
            padding: "8px 12px",
            background: color.white,
            boxSizing: "border-box",
          }}
        >
          {draft.keywords.map((value) => (
            <span
              key={value}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                border: `2px solid ${color.ink}`,
                background: color.sand,
                padding: "3px 8px",
                fontFamily: font.body,
                fontWeight: 600,
                fontSize: 12,
                color: color.ink,
              }}
            >
              {value.toUpperCase()}
              <button
                type="button"
                aria-label={`Remove ${value}`}
                onClick={() => draft.removeKeyword(value)}
                style={{ border: "none", background: "transparent", padding: 0, cursor: "pointer", fontSize: 11, color: color.ink }}
              >
                ✕
              </button>
            </span>
          ))}
          <input
            value={input}
            placeholder={draft.keywords.length === 0 ? "e.g. plumber, roofer, hvac repair (press Enter)" : "Add keyword..."}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter") return;
              e.preventDefault();
              commitInput();
            }}
            style={{
              border: "none",
              outline: "none",
              fontFamily: font.body,
              fontSize: 13,
              flex: 1,
              minWidth: 160,
              background: "transparent",
              color: color.ink,
            }}
          />
        </div>
        <div style={{ marginTop: 6, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
          <HelpText>Comma, semicolon or newline separated</HelpText>
          {input.trim() && (
            <NeoButton variant="secondary" size="sm" onClick={commitInput}>
              Add
            </NeoButton>
          )}
        </div>
        {error && (
          <div style={{ marginTop: 8 }}>
            <InlineWarning tone="pink" fontSize={12} fontWeight={700}>{error}</InlineWarning>
          </div>
        )}
        {notice && <p style={{ margin: "6px 0 0", fontFamily: font.body, fontSize: 12, color: color.ink60 }}>{notice}</p>}
      </div>

      {suggestions.isError && (
        <div style={{ background: color.sand, border: `2px solid ${color.rule}`, padding: 12, display: "flex", flexDirection: "column", gap: 8 }}>
          <InlineWarning tone="ink" fontSize={12} fontWeight={700}>Suggestions unavailable</InlineWarning>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
            {suggestions.error instanceof ApiError ? suggestions.error.message : "Couldn't reach the API server"} — you can still type keywords manually.
          </p>
          <div>
            <NeoButton variant="ghost" size="sm" onClick={() => suggestions.refetch()}>
              Retry
            </NeoButton>
          </div>
        </div>
      )}

      {suggestions.data && suggestions.data.length > 0 && (
        <div>
          <FieldLabel>Suggestions</FieldLabel>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 6 }}>
            {suggestions.data.slice(0, 12).map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => draft.addKeywords([s])}
                style={{
                  border: `2px solid ${color.ink}`,
                  background: color.white,
                  padding: "3px 8px",
                  fontFamily: font.body,
                  fontSize: 12,
                  color: color.ink,
                  cursor: "pointer",
                }}
              >
                + {s}
              </button>
            ))}
          </div>
        </div>
      )}

      <SubCard
        title={`Saved keyword packs (${packs.length})`}
        action={
          <NeoButton variant="ghost" size="sm" onClick={saveCurrentAsPack} disabled={draft.keywords.length === 0}>
            + Save current list
          </NeoButton>
        }
      >
        {packs.length === 0 ? (
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
            No saved packs yet — add keywords above, then save them for quick reuse.
          </p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column" }}>
            {packs.map((pack, idx) => (
              <div
                key={pack.name}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 10,
                  padding: "8px 0",
                  borderBottom: idx === packs.length - 1 ? "none" : `2px solid ${color.rule}`,
                }}
              >
                <div style={{ flex: 1, minWidth: 0 }}>
                  <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 12.5, color: color.ink }}>{pack.name}</p>
                  <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60 }}>
                    {pack.keywords.length} KEYWORD{pack.keywords.length === 1 ? "" : "S"}
                  </p>
                </div>
                <NeoButton variant="secondary" size="sm" onClick={() => applyPack(pack)}>
                  Use pack
                </NeoButton>
                <button
                  type="button"
                  onClick={() => deletePack(pack.name)}
                  aria-label={`Delete pack ${pack.name}`}
                  title="Delete pack"
                  style={{ border: "none", background: "transparent", cursor: "pointer", color: color.ink60, fontSize: 14, padding: 4 }}
                >
                  ✕
                </button>
              </div>
            ))}
          </div>
        )}
      </SubCard>
    </StepPanel>
  );
}

// ---------------------------------------------------------------------------
// Step 2: Areas (replaces standalone Locations page)
// ---------------------------------------------------------------------------

function StepAreas() {
  const draft = useJobDraft();
  const [tab, setTab] = useState<AreaTab>("Cascade");
  const [selected, setSelected] = useState<LocationTarget[]>([]);
  const [mode, setMode] = useState<QueueMode>("append");
  const [typed, setTyped] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [resetKey, setResetKey] = useState(0);
  const [areaSets, setAreaSets] = useState<AreaSet[]>(loadAreaSets);
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(new Set());

  const [radiusCenterLat, setRadiusCenterLat] = useState("");
  const [radiusCenterLon, setRadiusCenterLon] = useState("");
  const [radiusKm, setRadiusKm] = useState("50");
  const [radiusType, setRadiusType] = useState<"zip" | "city">("zip");
  const [radiusLoading, setRadiusLoading] = useState(false);

  const [boundsMinLat, setBoundsMinLat] = useState("");
  const [boundsMaxLat, setBoundsMaxLat] = useState("");
  const [boundsMinLon, setBoundsMinLon] = useState("");
  const [boundsMaxLon, setBoundsMaxLon] = useState("");
  const [boundsType, setBoundsType] = useState<"zip" | "city">("zip");
  const [boundsLoading, setBoundsLoading] = useState(false);

  const countries = useQuery({
    queryKey: ["geo", "countries"],
    queryFn: () => api.get<GeoOption[]>("/api/geo/countries"),
  });
  const unseeded = countries.isSuccess && countries.data.length === 0;

  function queue(batch: LocationTarget[]) {
    if (batch.length === 0) return;
    const previous = draft.locations.length;
    const added = draft.addLocations(batch, mode);
    setNotice(
      mode === "replace"
        ? `Queue replaced — ${added} area(s) queued, ${previous} removed.`
        : `Added ${added} of ${batch.length} — ${batch.length - added} already queued.`,
    );
  }

  function commitTyped() {
    const batch = typed
      .split(LOCATION_SEPARATORS)
      .map((part) => part.trim())
      .filter(Boolean)
      .map(labelToLocation);
    if (batch.length === 0) return;
    queue(batch);
    setTyped("");
  }

  async function performRadiusSearch() {
    if (!radiusCenterLat || !radiusCenterLon || !radiusKm) return;
    setRadiusLoading(true);
    try {
      const res = await api.get<{ items: GeoRadiusItem[]; total: number; truncated: boolean }>(
        `/api/geo/radius?lat=${radiusCenterLat}&lon=${radiusCenterLon}&radius_km=${radiusKm}&type=${radiusType}&limit=500`,
      );
      if (res.items.length === 0) {
        setNotice("Radius search found no results.");
      } else {
        const batch: LocationTarget[] = res.items.map((item) => ({
          id: item.id,
          label: radiusType === "zip" ? `${item.name}, ${item.cityName ?? ""}` : item.name,
          zipCode: radiusType === "zip" ? item.name : null,
          city: radiusType === "zip" ? (item.cityName ?? null) : item.name,
          region: null,
          country: null,
        }));
        queue(batch);
      }
    } catch (e) {
      setNotice(`Error: ${e instanceof Error ? e.message : "Radius search failed"}`);
    } finally {
      setRadiusLoading(false);
    }
  }

  async function performBoundsSearch() {
    if (!boundsMinLat || !boundsMaxLat || !boundsMinLon || !boundsMaxLon) return;
    setBoundsLoading(true);
    try {
      const res = await api.get<{ items: GeoRadiusItem[]; total: number; truncated: boolean }>(
        `/api/geo/bounds?min_lat=${boundsMinLat}&max_lat=${boundsMaxLat}&min_lon=${boundsMinLon}&max_lon=${boundsMaxLon}&type=${boundsType}&limit=500`,
      );
      if (res.items.length === 0) {
        setNotice("Polygon/Bounds search found no results.");
      } else {
        const batch: LocationTarget[] = res.items.map((item) => ({
          id: item.id,
          label: boundsType === "zip" ? `${item.name}, ${item.cityName ?? ""}` : item.name,
          zipCode: boundsType === "zip" ? item.name : null,
          city: boundsType === "zip" ? (item.cityName ?? null) : item.name,
          region: null,
          country: null,
        }));
        queue(batch);
      }
    } catch (e) {
      setNotice(`Error: ${e instanceof Error ? e.message : "Bounds search failed"}`);
    } finally {
      setBoundsLoading(false);
    }
  }

  function saveCurrentAsSet() {
    const name = window.prompt("Name this area set:");
    if (!name?.trim()) return;
    const next = [...areaSets.filter((s) => s.name !== name.trim()), { name: name.trim(), locations: draft.locations }];
    setAreaSets(next);
    saveAreaSets(next);
  }

  function applyAreaSet(set: AreaSet) {
    const added = draft.addLocations(set.locations, mode);
    setNotice(
      mode === "replace"
        ? `Replaced queue with ${added} area(s) from "${set.name}".`
        : `Added ${added} of ${set.locations.length} area(s) from "${set.name}".`,
    );
  }

  function deleteAreaSet(name: string) {
    const next = areaSets.filter((s) => s.name !== name);
    setAreaSets(next);
    saveAreaSets(next);
  }

  function toggleGroup(key: string) {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  const groups = useMemo(() => {
    const byRegion = new Map<string, LocationTarget[]>();
    for (const loc of draft.locations) {
      const key = loc.region ?? loc.label;
      if (!byRegion.has(key)) byRegion.set(key, []);
      byRegion.get(key)!.push(loc);
    }
    return [...byRegion.entries()];
  }, [draft.locations]);

  return (
    <StepPanel
      title="Areas"
      copy="Build the area queue this job runs over — cascade by ZIP, radius, bounds, or type areas manually."
    >
      {unseeded && (
        <div style={{ background: color.sand, border: `2px solid ${color.rule}`, padding: 12, fontFamily: font.body, fontSize: 12, color: color.ink }}>
          The geo reference database is empty — run <code>npm run seed</code> to import GeoNames, or type locations by hand below.
        </div>
      )}
      {countries.isError && (
        <div style={{ background: color.white, border: `3px solid ${color.ink}`, borderLeft: `6px solid ${color.pink}`, padding: 12 }}>
          <InlineWarning tone="ink" fontSize={12} fontWeight={400}>
            {countries.error instanceof ApiError ? countries.error.message : "Couldn't reach the API server"}
          </InlineWarning>
        </div>
      )}

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap", borderBottom: `2px solid ${color.rule}` }}>
        <div style={{ display: "flex", gap: "8px 18px", flexWrap: "wrap" }}>
          {AREA_TABS.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTab(t)}
              style={{
                border: "none",
                background: "transparent",
                padding: "0 0 8px",
                cursor: "pointer",
                borderBottom: tab === t ? `3px solid ${color.ink}` : "3px solid transparent",
                marginBottom: -2,
              }}
            >
              <span
                style={{
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 12,
                  letterSpacing: "0.36px",
                  textTransform: "uppercase",
                  color: tab === t ? color.ink : color.ink60,
                }}
              >
                {t}
              </span>
            </button>
          ))}
        </div>

        <div role="radiogroup" aria-label="When adding locations" style={{ display: "flex", alignItems: "center", gap: 12, paddingBottom: 6 }}>
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, letterSpacing: "0.3px", color: color.ink60 }}>
            MODE
          </span>
          {(["append", "replace"] as const).map((m) => (
            <label key={m} style={{ display: "flex", alignItems: "center", gap: 5, cursor: "pointer" }} onClick={() => setMode(m)}>
              <NeoRadio checked={mode === m} onChange={() => setMode(m)} />
              <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, color: mode === m ? color.ink : color.ink60 }}>
                {m.toUpperCase()}
              </span>
            </label>
          ))}
        </div>
      </div>

      {tab === "Cascade" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <ZipCascadeSelect onChange={setSelected} resetKey={resetKey} />
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            {selected.length > 0 ? (
              <NeoButton
                variant="primary"
                size="sm"
                onClick={() => {
                  queue(selected);
                  setSelected([]);
                  setResetKey((k) => k + 1);
                }}
              >
                {mode === "replace" ? `Replace with ${selected.length} area(s)` : `Add ${selected.length} area(s)`}
              </NeoButton>
            ) : (
              <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
                Select a country, state, and city above to choose ZIP codes or areas.
              </span>
            )}
          </div>
        </div>
      )}

      {tab === "Radius" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", gap: 14 }}>
            <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }} onClick={() => setRadiusType("zip")}>
              <NeoRadio checked={radiusType === "zip"} onChange={() => setRadiusType("zip")} />
              <span style={{ fontFamily: font.body, fontSize: 13, color: color.ink }}>ZIP Codes</span>
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }} onClick={() => setRadiusType("city")}>
              <NeoRadio checked={radiusType === "city"} onChange={() => setRadiusType("city")} />
              <span style={{ fontFamily: font.body, fontSize: 13, color: color.ink }}>Cities</span>
            </label>
          </div>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <input
              value={radiusCenterLat}
              onChange={(e) => setRadiusCenterLat(e.target.value)}
              placeholder="Lat (e.g. 30.2672)"
              style={{ flex: 1, minWidth: 130, height: 40, border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink, boxSizing: "border-box" }}
            />
            <input
              value={radiusCenterLon}
              onChange={(e) => setRadiusCenterLon(e.target.value)}
              placeholder="Lon (e.g. -97.7431)"
              style={{ flex: 1, minWidth: 130, height: 40, border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink, boxSizing: "border-box" }}
            />
            <input
              value={radiusKm}
              onChange={(e) => setRadiusKm(e.target.value)}
              placeholder="Radius (km)"
              style={{ width: 120, flexShrink: 0, height: 40, border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink, boxSizing: "border-box" }}
            />
          </div>
          <div>
            <NeoButton
              variant="primary"
              size="sm"
              disabled={!radiusCenterLat || !radiusCenterLon || !radiusKm || radiusLoading}
              onClick={performRadiusSearch}
            >
              {radiusLoading ? "Searching…" : "Search & add"}
            </NeoButton>
          </div>
        </div>
      )}

      {tab === "Polygon" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", gap: 14 }}>
            <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }} onClick={() => setBoundsType("zip")}>
              <NeoRadio checked={boundsType === "zip"} onChange={() => setBoundsType("zip")} />
              <span style={{ fontFamily: font.body, fontSize: 13, color: color.ink }}>ZIP Codes</span>
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }} onClick={() => setBoundsType("city")}>
              <NeoRadio checked={boundsType === "city"} onChange={() => setBoundsType("city")} />
              <span style={{ fontFamily: font.body, fontSize: 13, color: color.ink }}>Cities</span>
            </label>
          </div>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <input
              value={boundsMinLat}
              onChange={(e) => setBoundsMinLat(e.target.value)}
              placeholder="Min Lat"
              style={{ flex: 1, minWidth: 100, height: 40, border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink, boxSizing: "border-box" }}
            />
            <input
              value={boundsMaxLat}
              onChange={(e) => setBoundsMaxLat(e.target.value)}
              placeholder="Max Lat"
              style={{ flex: 1, minWidth: 100, height: 40, border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink, boxSizing: "border-box" }}
            />
            <input
              value={boundsMinLon}
              onChange={(e) => setBoundsMinLon(e.target.value)}
              placeholder="Min Lon"
              style={{ flex: 1, minWidth: 100, height: 40, border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink, boxSizing: "border-box" }}
            />
            <input
              value={boundsMaxLon}
              onChange={(e) => setBoundsMaxLon(e.target.value)}
              placeholder="Max Lon"
              style={{ flex: 1, minWidth: 100, height: 40, border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink, boxSizing: "border-box" }}
            />
          </div>
          <div>
            <NeoButton
              variant="primary"
              size="sm"
              disabled={!boundsMinLat || !boundsMaxLat || !boundsMinLon || !boundsMaxLon || boundsLoading}
              onClick={performBoundsSearch}
            >
              {boundsLoading ? "Searching…" : "Search & add"}
            </NeoButton>
          </div>
        </div>
      )}

      {tab === "Type an area" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
            <div style={{ flex: 1, minWidth: 200 }}>
              <FieldLabel>Area name(s)</FieldLabel>
              <div style={{ marginTop: 6 }}>
                <input
                  value={typed}
                  placeholder="Austin, TX; Dallas, TX"
                  onChange={(e) => setTyped(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key !== "Enter") return;
                    e.preventDefault();
                    commitTyped();
                  }}
                  style={{ width: "100%", height: 40, boxSizing: "border-box", border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 13, background: color.white, color: color.ink }}
                />
              </div>
            </div>
            <NeoButton variant="primary" size="sm" disabled={!typed.trim()} onClick={commitTyped}>
              Add
            </NeoButton>
          </div>
          <HelpText>Semicolon or newline separated — commas stay inside each area name</HelpText>
        </div>
      )}

      {notice && <p style={{ margin: 0, fontFamily: font.body, fontSize: 12, color: color.ink60 }}>{notice}</p>}

      <SubCard
        title={`Area queue (${draft.locations.length})`}
        action={
          draft.locations.length > 0 ? (
            <NeoButton variant="ghost" size="sm" onClick={draft.clearLocations}>
              Clear all
            </NeoButton>
          ) : undefined
        }
      >
        {draft.locations.length === 0 ? (
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
            Nothing queued yet — use Cascade, Radius, Polygon, or Type an area above.
          </p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10, maxHeight: 240, overflowY: "auto" }}>
            {groups.map(([groupKey, groupLocations]) => {
              const collapsed = collapsedGroups.has(groupKey);
              const zipCount = groupLocations.filter((l) => l.zipCode).length;
              return (
                <div key={groupKey} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <button
                      type="button"
                      onClick={() => toggleGroup(groupKey)}
                      style={{ display: "flex", alignItems: "center", gap: 6, border: "none", background: "transparent", cursor: "pointer", padding: 0 }}
                    >
                      <span style={{ fontSize: 11, color: color.ink }}>{collapsed ? "▸" : "▾"}</span>
                      <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11.5, letterSpacing: "0.3px", color: color.ink }}>
                        {groupKey.toUpperCase()} · {zipCount || groupLocations.length} {zipCount ? "ZIP CODES" : "AREA(S)"}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => groupLocations.forEach((l) => draft.removeLocation(l.id))}
                      style={{ border: "none", background: "transparent", cursor: "pointer", fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60, textTransform: "uppercase" }}
                    >
                      Clear group
                    </button>
                  </div>
                  {!collapsed && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                      {groupLocations.slice(0, 60).map((l) => (
                        <span
                          key={l.id}
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: 5,
                            border: `2px solid ${color.ink}`,
                            background: color.white,
                            padding: "2px 7px",
                            fontFamily: font.body,
                            fontSize: 11.5,
                            color: color.ink,
                          }}
                        >
                          {l.zipCode ?? l.label}
                          <button
                            type="button"
                            aria-label={`Remove ${l.zipCode ?? l.label}`}
                            onClick={() => draft.removeLocation(l.id)}
                            style={{ border: "none", background: "transparent", padding: 0, cursor: "pointer", fontSize: 11, color: color.ink }}
                          >
                            ✕
                          </button>
                        </span>
                      ))}
                      {groupLocations.length > 60 && (
                        <span style={{ fontFamily: font.body, fontSize: 11.5, color: color.ink60, alignSelf: "center" }}>
                          +{groupLocations.length - 60} more
                        </span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </SubCard>

      <SubCard
        title={`Saved area sets (${areaSets.length})`}
        action={
          <NeoButton variant="ghost" size="sm" onClick={saveCurrentAsSet} disabled={draft.locations.length === 0}>
            + Save current queue
          </NeoButton>
        }
      >
        {areaSets.length === 0 ? (
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
            No saved area sets yet — queue areas above, then save them for reuse.
          </p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column" }}>
            {areaSets.map((set, idx) => (
              <div
                key={set.name}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 10,
                  padding: "8px 0",
                  borderBottom: idx === areaSets.length - 1 ? "none" : `2px solid ${color.rule}`,
                }}
              >
                <div style={{ flex: 1, minWidth: 0 }}>
                  <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 12.5, color: color.ink }}>{set.name}</p>
                  <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink60 }}>
                    {set.locations.length} AREA{set.locations.length === 1 ? "" : "S"}
                  </p>
                </div>
                <NeoButton variant="secondary" size="sm" onClick={() => applyAreaSet(set)}>
                  Use set
                </NeoButton>
                <button
                  type="button"
                  aria-label={`Delete saved area set ${set.name}`}
                  onClick={() => deleteAreaSet(set.name)}
                  style={{ border: "none", background: "transparent", cursor: "pointer", color: color.ink60, fontSize: 14, padding: 4 }}
                >
                  ✕
                </button>
              </div>
            ))}
          </div>
        )}
      </SubCard>
    </StepPanel>
  );
}

// ---------------------------------------------------------------------------
// Step 3: Enrichment
// ---------------------------------------------------------------------------

function ToggleRow({
  title,
  copy,
  checked,
  onChange,
  disabled,
  disabledNote,
}: {
  title: string;
  copy: string;
  checked: boolean;
  onChange?: (v: boolean) => void;
  disabled?: boolean;
  disabledNote?: string;
}) {
  return (
    <div style={{ border: `2px solid ${color.rule}`, background: color.white, padding: 14, display: "flex", justifyContent: "space-between", gap: 16, alignItems: "flex-start" }}>
      <div style={{ flex: 1 }}>
        <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 13, color: disabled ? color.ink60 : color.ink }}>{title}</p>
        <p style={{ margin: "4px 0 0", fontFamily: font.body, fontSize: 12, color: color.ink60 }}>{copy}</p>
        {disabled && disabledNote && (
          <p style={{ margin: "4px 0 0", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink60 }}>
            {disabledNote}
          </p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => onChange?.(!checked)}
        style={{
          width: 44,
          height: 24,
          border: `3px solid ${color.ink}`,
          background: disabled ? color.rule : checked ? color.green : color.sand,
          position: "relative",
          flexShrink: 0,
          cursor: disabled ? "default" : "pointer",
          opacity: disabled ? 0.6 : 1,
        }}
      >
        <span
          style={{
            position: "absolute",
            top: 1,
            left: checked ? 22 : 1,
            width: 16,
            height: 16,
            background: checked ? color.onAccent : color.ink,
          }}
        />
      </button>
    </div>
  );
}

function StepEnrichment() {
  const queryClient = useQueryClient();
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => api.get<AppSettings>("/api/settings/"),
  });
  const save = useMutation({
    mutationFn: (patch: Partial<AppSettings>) => api.patch<AppSettings>("/api/settings/", patch),
    onSuccess: (updated) => {
      queryClient.setQueryData(["settings"], updated);
    },
  });

  return (
    <StepPanel title="Enrichment" copy="Optional installation-wide passes that run after a place is found. Each adds proxy bandwidth and runtime.">
      <ToggleRow
        title="Deep crawl"
        copy="Follow internal links to find contact, mobile, decision makers, and about pages beyond the landing page."
        checked={settingsQuery.data?.deepCrawlEnabled ?? false}
        onChange={(v) => save.mutate({ deepCrawlEnabled: v })}
      />
      <ToggleRow
        title="Email verification"
        copy="Verify syntax and MX records for scraped email addresses."
        checked={settingsQuery.data?.emailVerificationMode === "syntax_mx"}
        onChange={(v) => save.mutate({ emailVerificationMode: v ? "syntax_mx" : "off" })}
      />
      <ToggleRow
        title="Tech fingerprint"
        copy="Detect CMS, analytics, and tech stack from each site's page source."
        checked={settingsQuery.data?.techFingerprintEnabled ?? false}
        onChange={(v) => save.mutate({ techFingerprintEnabled: v })}
      />
      <ToggleRow
        title="Waterfall email & mobile enrichment"
        copy="Cascades across third-party APIs (Hunter, Prospeo, Datagma, Findymail) when crawler discovers no email or generic inboxes."
        checked={settingsQuery.data?.waterfallEnrichmentEnabled ?? false}
        onChange={(v) => save.mutate({ waterfallEnrichmentEnabled: v })}
      />
      <ToggleRow
        title="Adaptive subdivision depth"
        copy="How aggressively dense areas are split into smaller sub-searches to avoid missing places."
        checked={false}
        disabled
        disabledNote="Not yet available"
      />
    </StepPanel>
  );
}

// ---------------------------------------------------------------------------
// Step 4: Review & Run
// ---------------------------------------------------------------------------

function RadioRow({
  label,
  copy,
  checked,
  disabled,
  onSelect,
}: {
  label: string;
  copy: string;
  checked: boolean;
  disabled?: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={checked}
      disabled={disabled}
      onClick={onSelect}
      style={{
        flex: 1,
        textAlign: "left",
        display: "flex",
        gap: 10,
        alignItems: "flex-start",
        padding: 14,
        background: checked ? color.sand : color.white,
        border: `3px solid ${color.ink}`,
        borderRadius: 0,
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.6 : 1,
      }}
    >
      <div style={{ marginTop: 2, flexShrink: 0 }}>
        <NeoRadio checked={checked} onChange={onSelect} disabled={disabled} />
      </div>
      <span>
        <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 13, color: color.ink }}>{label}</p>
        <p style={{ margin: "2px 0 0", fontFamily: font.body, fontSize: 12, color: color.ink60 }}>{copy}</p>
        {disabled && (
          <p style={{ margin: "4px 0 0", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink60 }}>
            Coming soon
          </p>
        )}
      </span>
    </button>
  );
}

function SummaryRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 11, letterSpacing: "0.42px", textTransform: "uppercase", color: color.ink60 }}>
        {label}
      </p>
      <p style={{ margin: "2px 0 0", fontFamily: font.body, fontSize: 13, color: color.ink }}>{value}</p>
    </div>
  );
}

function StepReview({
  name,
  onNameChange,
  saveAsTemplate,
  onSaveAsTemplateChange,
}: {
  name: string;
  onNameChange: (v: string) => void;
  saveAsTemplate: boolean;
  onSaveAsTemplateChange: (v: boolean) => void;
}) {
  const draft = useJobDraft();

  return (
    <StepPanel title="Review & run" copy="Name the job, choose the maps source, and launch it immediately.">
      <div>
        <FieldLabel>Job name</FieldLabel>
        <div style={{ marginTop: 6 }}>
          <input
            value={name}
            onChange={(e) => onNameChange(e.target.value)}
            placeholder="Plumbers & HVAC — TX/OK"
            style={{ width: "100%", height: 44, boxSizing: "border-box", border: `3px solid ${color.ink}`, padding: "0 12px", fontFamily: font.body, fontSize: 14, background: color.white, color: color.ink }}
          />
        </div>
      </div>

      <div>
        <FieldLabel>Source</FieldLabel>
        <div role="radiogroup" className="neo-responsive-row" style={{ display: "flex", gap: 12, marginTop: 6 }}>
          <RadioRow
            label="Google Maps"
            copy="Proven scrape path — the default for every job."
            checked={draft.source === "google"}
            onSelect={() => draft.setSource("google")}
          />
          <RadioRow
            label="Bing Maps"
            copy="Same keyword/area targeting against Bing's map listings."
            checked={draft.source === "bing"}
            onSelect={() => draft.setSource("bing")}
          />
        </div>
      </div>

      <div>
        <FieldLabel>When to run</FieldLabel>
        <div role="radiogroup" className="neo-responsive-row" style={{ display: "flex", gap: 12, marginTop: 6 }}>
          <RadioRow
            label="Run now"
            copy="Start immediately and monitor progress live in the Jobs list below."
            checked
            onSelect={() => {}}
          />
          <RadioRow
            label="Attach a schedule"
            copy="Create recurring runs from the Schedules page."
            checked={false}
            disabled
            onSelect={() => {}}
          />
        </div>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <NeoCheckbox checked={saveAsTemplate} onChange={() => onSaveAsTemplateChange(!saveAsTemplate)} />
        <span style={{ fontFamily: font.body, fontSize: 13, color: color.ink, cursor: "pointer" }} onClick={() => onSaveAsTemplateChange(!saveAsTemplate)}>
          Save this configuration as a reusable template
        </span>
      </div>

      <div style={{ background: color.sand, border: `2px solid ${color.ink}`, padding: 14, display: "flex", flexDirection: "column", gap: 10 }}>
        <SummaryRow label="Source" value={draft.source === "bing" ? "Bing Maps" : "Google Maps"} />
        <SummaryRow label="Keywords" value={draft.keywords.length ? draft.keywords.join(", ") : "None"} />
        <SummaryRow
          label="Areas"
          value={
            draft.locations.length
              ? `${draft.locations.length} area(s) across ${new Set(draft.locations.map((l) => l.region ?? l.label)).size} region(s)`
              : "None"
          }
        />
      </div>
    </StepPanel>
  );
}

// ---------------------------------------------------------------------------
// Jobs monitor (shows running, queued, paused, and completed/failed jobs)
// ---------------------------------------------------------------------------

type JobFilter = "all" | "active" | "done" | "failed";
const TABLE_HEADERS = ["JOB", "SOURCE", "STATUS", "PROGRESS", "CREATED", "LEADS", "ACTIONS"];

function JobsMonitor({
  jobs,
  isLoading,
  isError,
  onRetry,
  workersUnreachable,
  onRefresh,
  isFetching,
}: {
  jobs: Job[];
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  workersUnreachable: boolean;
  onRefresh: () => void;
  isFetching: boolean;
}) {
  const navigate = useNavigate();
  const [filter, setFilter] = useState<JobFilter>("all");

  const counts = useMemo(() => {
    let active = 0;
    let done = 0;
    let failed = 0;
    for (const j of jobs) {
      if (LIVE_STATUSES.has(j.status)) active++;
      else if (j.status === "done") done++;
      else if (FAILED_STATUSES.has(j.status)) failed++;
    }
    return { all: jobs.length, active, done, failed };
  }, [jobs]);

  const ordered = useMemo(() => {
    const filtered = jobs.filter((j) => {
      if (filter === "active") return LIVE_STATUSES.has(j.status);
      if (filter === "done") return j.status === "done";
      if (filter === "failed") return FAILED_STATUSES.has(j.status);
      return true;
    });
    return [...filtered].sort((a, b) => {
      const aLive = LIVE_STATUSES.has(a.status) ? 0 : 1;
      const bLive = LIVE_STATUSES.has(b.status) ? 0 : 1;
      if (aLive !== bLive) return aLive - bLive;
      return new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime();
    });
  }, [jobs, filter]);

  const filters: { id: JobFilter; label: string; count: number }[] = [
    { id: "all", label: "All", count: counts.all },
    { id: "active", label: "Active", count: counts.active },
    { id: "done", label: "Done", count: counts.done },
    { id: "failed", label: "Failed / Cancelled", count: counts.failed },
  ];

  return (
    <section
      id="jobs"
      style={{
        background: color.white,
        border: `3px solid ${color.ink}`,
        boxShadow: `6px 6px 0px 0px ${color.ink}`,
        padding: 20,
        display: "flex",
        flexDirection: "column",
        gap: 16,
        scrollMarginTop: 80,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink }}>JOBS</h2>
          {counts.active > 0 && (
            <span
              style={{
                border: `2px solid ${color.ink}`,
                background: color.green,
                color: color.onAccent,
                padding: "2px 8px",
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11,
                textTransform: "uppercase",
                letterSpacing: "0.3px",
              }}
            >
              ● {counts.active} live
            </span>
          )}
        </div>
        <NeoButton variant="secondary" size="sm" onClick={onRefresh} disabled={isFetching}>
          {isFetching ? "Refreshing…" : "Refresh"}
        </NeoButton>
      </div>

      {workersUnreachable && (
        <div
          style={{
            border: `2px solid ${color.ink}`,
            background: color.pink,
            color: color.onAccent,
            padding: "10px 14px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 8,
          }}
        >
          <InlineWarning tone="onAccent" fontSize={12} fontWeight={700}>
            Background workers or Redis are unreachable — queued or running jobs cannot make progress right now.
          </InlineWarning>
          <NeoButton variant="secondary" size="sm" onClick={() => navigate("/system")}>
            Check System Health
          </NeoButton>
        </div>
      )}

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
        {filters.map((f) => {
          const active = filter === f.id;
          return (
            <button
              key={f.id}
              type="button"
              onClick={() => setFilter(f.id)}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                padding: "5px 10px",
                border: `2px solid ${color.ink}`,
                background: active ? color.yellow : color.white,
                color: active ? color.onAccent : color.ink,
                boxShadow: active ? `2px 2px 0px 0px ${color.ink}` : "none",
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11.5,
                textTransform: "uppercase",
                letterSpacing: "0.3px",
                cursor: "pointer",
              }}
            >
              <span>{f.label}</span>
              <span style={{ fontFamily: font.mono, fontVariantNumeric: "tabular-nums" }}>{f.count}</span>
            </button>
          );
        })}
      </div>

      {isError ? (
        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-start", gap: 10, padding: 16, border: `2px solid ${color.pink}`, background: color.sand }}>
          <InlineWarning tone="ink" fontSize={13} fontWeight={700}>Couldn&rsquo;t load jobs</InlineWarning>
          <NeoButton variant="destructive" size="sm" onClick={onRetry}>
            Retry
          </NeoButton>
        </div>
      ) : isLoading ? (
        <div style={{ width: "100%" }}>
          <div className="neo-skeleton" style={{ height: 36, borderBottom: `3px solid ${color.ink}` }} />
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="neo-skeleton" style={{ height: 40, border: `3px solid ${color.rule}`, borderTop: "none", marginTop: -3 }} />
          ))}
        </div>
      ) : ordered.length === 0 ? (
        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 12, padding: 36 }}>
          <div style={{ transform: "rotate(6deg)" }}>
            <div style={{ width: 52, height: 52, background: color.yellow, border: `3px solid ${color.ink}` }} />
          </div>
          <p style={{ margin: 0, fontFamily: font.head, fontSize: 20, color: color.ink, textAlign: "center" }}>
            {jobs.length === 0 ? "NO JOBS YET" : "NO MATCHING JOBS"}
          </p>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 13, color: color.ink60, textAlign: "center", maxWidth: 400 }}>
            {jobs.length === 0
              ? "Configure your keywords and areas in the wizard above, then launch your first scrape job."
              : "No jobs match the selected filter."}
          </p>
        </div>
      ) : (
        <>
          <div className="neo-responsive-table" style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", minWidth: 820 }}>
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
                {ordered.map((job, i) => {
                  const note = jobProgressNote(job, workersUnreachable);
                  return (
                    <tr
                      key={job.id}
                      className="neo-row-enter"
                      style={{ borderBottom: `2px solid ${color.rule}`, minHeight: 44, ["--neo-delay" as string]: `${Math.min(i, 12) * 24}ms` }}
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
                          {note && (
                            <span style={{ fontFamily: font.body, fontSize: 11, fontWeight: note.tone === "warn" ? 700 : 500, color: note.tone === "warn" ? textColor.pink : color.ink60, whiteSpace: "nowrap" }}>
                              {note.text}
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
                        <div style={{ display: "inline-flex", alignItems: "center", gap: 8, justifyContent: "flex-end" }}>
                          <JobControls job={job} dense />
                          <NeoButton variant="ghost" size="sm" onClick={() => navigate(`/results/${job.id}`)}>
                            Results
                          </NeoButton>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="neo-responsive-cards">
            {ordered.map((job, i) => {
              const note = jobProgressNote(job, workersUnreachable);
              return (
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
                  <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                    <NeoProgress pct={job.progressPct ?? 0} showLabel={!(job.status === "done" && (job.progressPct ?? 0) < 100)} />
                    {note && (
                      <span style={{ fontFamily: font.body, fontSize: 11, fontWeight: note.tone === "warn" ? 700 : 500, color: note.tone === "warn" ? textColor.pink : color.ink60 }}>
                        {note.text}
                      </span>
                    )}
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
                    <span>{job.source === "bing" ? "Bing" : "Google"} · {timeAgo(job.createdAt)}</span>
                    <span style={{ fontFamily: font.mono, color: color.ink, fontVariantNumeric: "tabular-nums" }}>
                      {(job.leadsCount ?? 0).toLocaleString()} leads
                    </span>
                  </div>
                  <div className="neo-card-action-bar">
                    <JobControls job={job} dense />
                    <NeoButton variant="ghost" size="sm" onClick={() => navigate(`/results/${job.id}`)}>
                      Results
                    </NeoButton>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Unified Scraper Page
// ---------------------------------------------------------------------------

export default function Scraper() {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const draft = useJobDraft();
  const { license } = useAuth();

  const [step, setStep] = useState<StepIndex>(0);
  const [jobName, setJobName] = useState("");
  const [saveAsTemplate, setSaveAsTemplate] = useState(false);
  const [lastCreatedJob, setLastCreatedJob] = useState<Job | null>(null);

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => api.get<AppSettings>("/api/settings/"),
  });

  const jobsQuery = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.get<Page<Job>>("/api/jobs/?page=1&page_size=50"),
    refetchInterval: (query) =>
      query.state.data?.items.some((job) => LIVE_STATUSES.has(job.status)) ? 3000 : false,
  });

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.get<SystemHealthResponse>("/api/system/"),
    refetchInterval: 15000,
  });

  const log = useSystemLogSocket(true);
  const latestEventType = log.entries[0]?.type;
  useEffect(() => {
    if (!latestEventType || !STATS_INVALIDATING_EVENTS.has(latestEventType)) return;
    queryClient.invalidateQueries({ queryKey: ["jobs"] });
    queryClient.invalidateQueries({ queryKey: ["jobs", "stats"] });
  }, [latestEventType, queryClient]);

  // Honor /scraper#jobs deep-link from Dashboard quick actions.
  useEffect(() => {
    if (location.hash !== "#jobs") return;
    const el = document.getElementById("jobs");
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [location.hash]);

  const workersUnreachable =
    !!healthQuery.data &&
    (healthQuery.data.components.redis.status !== "up" ||
      healthQuery.data.components.celeryWorkers.status !== "up");

  const jobs = jobsQuery.data?.items ?? [];
  const activeCount = jobs.filter((j) => LIVE_STATUSES.has(j.status)).length;

  const estimate = useMemo(
    () => estimateCost(draft.keywords.length, draft.locations.length, settingsQuery.data?.deepCrawlEnabled ?? false),
    [draft.keywords.length, draft.locations.length, settingsQuery.data?.deepCrawlEnabled],
  );

  const maxTargets = 2000;
  const overLimit = estimate.targets > maxTargets;
  const licenseBlocked = license !== null && !license.active;

  const createJob = useMutation({
    mutationFn: async () => {
      const locations = draft.locations.map(({ label, zipCode, city, region, country }) => ({
        label,
        zipCode,
        city,
        region,
        country,
      }));
      if (saveAsTemplate) {
        await api.post("/api/templates/", {
          name: jobName.trim() || "Untitled template",
          keywords: draft.keywords,
          locations,
          source: draft.source,
        });
      }
      return api.post<Job>("/api/jobs/", {
        keywords: draft.keywords,
        locations,
        source: draft.source,
        name: jobName.trim() || undefined,
      });
    },
    onSuccess: (job) => {
      draft.clearKeywords();
      draft.clearLocations();
      setJobName("");
      setSaveAsTemplate(false);
      setStep(0);
      setLastCreatedJob(job);
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
      queryClient.invalidateQueries({ queryKey: ["jobs", "stats"] });
      requestAnimationFrame(() => {
        document.getElementById("jobs")?.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    },
  });

  const canLeaveStep1 = draft.keywords.length > 0;
  const canLeaveStep2 = draft.locations.length > 0;

  function goNext() {
    if (step < 3) setStep((s) => (s + 1) as StepIndex);
  }
  function goBack() {
    if (step > 0) setStep((s) => (s - 1) as StepIndex);
  }

  const blockingBanner = licenseBlocked ? (
    <BlockingBanner
      title="No active license"
      body="Your organization's MapScrape license is inactive or expired. Extend it from the CLI, or contact your account admin."
      code="npm run license -- extend"
    />
  ) : overLimit ? (
    <BlockingBanner
      title="Target limit exceeded"
      body={`${estimate.targets.toLocaleString()} targets (${draft.keywords.length} keywords × ${draft.locations.length} areas) exceeds the ${maxTargets.toLocaleString()} per-job limit — remove keywords or narrow the area queue before continuing.`}
    />
  ) : null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
      <div className="neo-responsive-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 28, color: color.ink }}>SCRAPER</h1>
          <p style={{ margin: "4px 0 0", fontFamily: font.body, fontSize: 13.5, color: color.ink60 }}>
            Build and launch a scrape job, then monitor active and recent runs right below.
          </p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <NeoButton
            variant="secondary"
            size="sm"
            onClick={() => document.getElementById("jobs")?.scrollIntoView({ behavior: "smooth", block: "start" })}
          >
            {activeCount > 0 ? `Running jobs (${activeCount}) ↓` : `Jobs (${jobs.length}) ↓`}
          </NeoButton>
        </div>
      </div>

      {lastCreatedJob && (
        <div
          role="status"
          style={{
            border: `3px solid ${color.ink}`,
            boxShadow: `4px 4px 0px 0px ${color.ink}`,
            background: color.green,
            color: color.onAccent,
            padding: "12px 16px",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 13 }}>
            Job #{lastCreatedJob.id.slice(0, 8)} {lastCreatedJob.name ? `("${lastCreatedJob.name}") ` : ""}started — track live progress in the Jobs table below.
          </p>
          <div style={{ display: "flex", gap: 8 }}>
            <NeoButton variant="secondary" size="sm" onClick={() => navigate(`/results/${lastCreatedJob.id}`)}>
              Open Results →
            </NeoButton>
            <button
              type="button"
              aria-label="Dismiss notification"
              onClick={() => setLastCreatedJob(null)}
              style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, fontSize: 14, color: color.onAccent, padding: "0 6px" }}
            >
              ✕
            </button>
          </div>
        </div>
      )}

      {/* Full Job Creation Wizard */}
      <section
        style={{
          background: color.white,
          border: `3px solid ${color.ink}`,
          boxShadow: `6px 6px 0px 0px ${color.ink}`,
          padding: 20,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, marginBottom: 16, flexWrap: "wrap" }}>
          <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink }}>NEW SCRAPE JOB</h2>
          {(draft.keywords.length > 0 || draft.locations.length > 0) && (
            <span style={{ fontFamily: font.mono, fontSize: 11.5, color: color.ink60, fontVariantNumeric: "tabular-nums" }}>
              {draft.keywords.length} kw × {draft.locations.length} area = {draft.targetCount.toLocaleString()} target{draft.targetCount === 1 ? "" : "s"}
            </span>
          )}
        </div>

        <Stepper current={step} onStepClick={setStep} />

        {blockingBanner && <div style={{ marginBottom: 20 }}>{blockingBanner}</div>}

        {createJob.isError && (
          <div style={{ marginBottom: 20 }}>
            <BlockingBanner
              title="Couldn't start job"
              body={createJob.error instanceof ApiError ? createJob.error.message : "Couldn't reach the API server"}
            />
          </div>
        )}

        <div className="neo-responsive-row" style={{ display: "flex", gap: 24, alignItems: "flex-start" }}>
          {step === 0 && <StepKeywords />}
          {step === 1 && <StepAreas />}
          {step === 2 && <StepEnrichment />}
          {step === 3 && (
            <StepReview
              name={jobName}
              onNameChange={setJobName}
              saveAsTemplate={saveAsTemplate}
              onSaveAsTemplateChange={setSaveAsTemplate}
            />
          )}
          <CostPanel estimate={estimate} overLimit={overLimit} maxTargets={maxTargets} />
        </div>

        <WizardFooter
          onBack={goBack}
          backDisabled={step === 0}
          onNext={step === 3 ? () => createJob.mutate() : goNext}
          nextLabel={step === 3 ? "Save & run job" : `Next: ${["Areas", "Enrichment", "Review", ""][step]}`}
          nextDisabled={
            licenseBlocked ||
            overLimit ||
            (step === 0 && !canLeaveStep1) ||
            (step === 1 && !canLeaveStep2) ||
            (step === 3 && createJob.isPending)
          }
          disabledReason={
            licenseBlocked
              ? "Active license required to start a job"
              : overLimit
                ? `Exceeds ${maxTargets.toLocaleString()}-target limit`
                : step === 0 && !canLeaveStep1
                  ? "Add at least 1 keyword"
                  : step === 1 && !canLeaveStep2
                    ? "Add at least 1 area"
                    : undefined
          }
          nextLoading={step === 3 && createJob.isPending}
        />
      </section>

      {/* Active & Recent Jobs Monitor */}
      <JobsMonitor
        jobs={jobs}
        isLoading={jobsQuery.isLoading}
        isError={jobsQuery.isError}
        onRetry={() => jobsQuery.refetch()}
        workersUnreachable={workersUnreachable}
        onRefresh={() => jobsQuery.refetch()}
        isFetching={jobsQuery.isFetching}
      />
    </div>
  );
}
