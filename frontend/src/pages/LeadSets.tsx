// Lead Sets page (/lead-sets and /lead-sets/:setId):
// Dedicated workspace to explore, filter, sort, expand, merge, split, tag, and
// export leads across all scraping jobs inside deduplicated custom Lead Sets.

import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import AddIcon from "@mui/icons-material/Add";
import MergeTypeIcon from "@mui/icons-material/MergeType";
import CallSplitIcon from "@mui/icons-material/CallSplit";
import FileDownloadIcon from "@mui/icons-material/FileDownload";
import FilterListIcon from "@mui/icons-material/FilterList";
import EditIcon from "@mui/icons-material/Edit";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import DriveFileMoveIcon from "@mui/icons-material/DriveFileMove";
import CloseIcon from "@mui/icons-material/Close";
import SearchIcon from "@mui/icons-material/Search";
import LayersIcon from "@mui/icons-material/Layers";
import LeadDetailDrawer from "../components/LeadDetailDrawer";
import NeoButton from "../components/neo/NeoButton";
import InlineWarning from "../components/neo/InlineWarning";
import LeadExpandableTable, {
  type LeadSortBy,
} from "../components/leadsets/LeadExpandableTable";
import LeadFilterBuilder, {
  EMPTY_FILTER_SPEC,
  formatRuleChip,
  getCompleteRules,
  serializeFilterSpec,
} from "../components/leadsets/LeadFilterBuilder";
import {
  AddToSetModal,
  BulkTagModal,
  DeleteSetModal,
  ExportLeadsModal,
  ImportFromJobsModal,
  MergeSetsModal,
  SetFormModal,
  SplitSetModal,
} from "../components/leadsets/LeadSetModals";
import {
  formatMergeStats,
  inputStyle,
  setColorMeta,
} from "../components/leadsets/leadSetColors";
import { api, ApiError } from "../api/client";
import { useDebounced } from "../hooks/useDebounced";
import { color, font, shadow } from "../theme/neobrutalist";
import type {
  ExportColumnGroup,
  ExportFormat,
  LeadFacets,
  LeadFilterSpec,
  LeadIdsResponse,
  LeadRow,
  LeadSetDetail,
  LeadSetsResponse,
  LeadStatus,
  Page,
  RemoveMembersResponse,
} from "../types";

type TriState = boolean | null;

interface Filters {
  jobIds: string[];
  category: string;
  city: string;
  state: string;
  status: string;
  sentiment: string;
  tag: string;
  minRating: string;
  minReviews: string;
  suppressed: "include" | "exclude" | "only";
  hasEmail: TriState;
  hasPhone: TriState;
  hasMobile: TriState;
  hasWebsite: TriState;
  hasAddress: TriState;
  hasDecisionMaker: TriState;
  hasSocials: TriState;
  isUnclaimed: TriState;
  scrapedAfter: string;
  scrapedBefore: string;
}

const EMPTY_FILTERS: Filters = {
  jobIds: [],
  category: "",
  city: "",
  state: "",
  status: "",
  sentiment: "",
  tag: "",
  minRating: "",
  minReviews: "",
  suppressed: "include",
  hasEmail: null,
  hasPhone: null,
  hasMobile: null,
  hasWebsite: null,
  hasAddress: null,
  hasDecisionMaker: null,
  hasSocials: null,
  isUnclaimed: null,
  scrapedAfter: "",
  scrapedBefore: "",
};

function buildLeadQueryParams(
  scope: string,
  search: string,
  filters: Filters,
  filterSpec: LeadFilterSpec,
  extras?: Record<string, string>,
): URLSearchParams {
  const p = new URLSearchParams();
  if (scope !== "all") p.set("set_id", scope);
  if (search.trim()) p.set("q", search.trim());
  if (filters.jobIds.length > 0) p.set("job_ids", filters.jobIds.join(","));
  if (filters.category) p.set("category", filters.category);
  if (filters.city) p.set("city", filters.city);
  if (filters.state) p.set("state", filters.state);
  if (filters.status) p.set("status", filters.status);
  if (filters.sentiment) p.set("sentiment", filters.sentiment);
  if (filters.tag) p.set("tag", filters.tag);
  if (filters.minRating) p.set("min_rating", filters.minRating);
  if (filters.minReviews) p.set("min_reviews", filters.minReviews);
  if (filters.suppressed !== "include") p.set("suppressed", filters.suppressed);
  if (filters.hasEmail !== null) p.set("has_email", String(filters.hasEmail));
  if (filters.hasPhone !== null) p.set("has_phone", String(filters.hasPhone));
  if (filters.hasMobile !== null) p.set("has_mobile", String(filters.hasMobile));
  if (filters.hasWebsite !== null) p.set("has_website", String(filters.hasWebsite));
  if (filters.hasAddress !== null) p.set("has_address", String(filters.hasAddress));
  if (filters.hasDecisionMaker !== null) p.set("has_decision_maker", String(filters.hasDecisionMaker));
  if (filters.hasSocials !== null) p.set("has_socials", String(filters.hasSocials));
  if (filters.isUnclaimed !== null) p.set("is_unclaimed", String(filters.isUnclaimed));
  if (filters.scrapedAfter) p.set("scraped_after", filters.scrapedAfter);
  if (filters.scrapedBefore) p.set("scraped_before", filters.scrapedBefore);
  const serializedRules = serializeFilterSpec(filterSpec);
  if (serializedRules) p.set("filters", serializedRules);
  if (extras) {
    Object.entries(extras).forEach(([k, v]) => p.set(k, v));
  }
  return p;
}

function KpiChip({ label, value }: { label: string; value: string }) {
  return (
    <div
      style={{
        background: color.white,
        border: `2px solid ${color.ink}`,
        padding: "8px 12px",
        minWidth: 96,
      }}
    >
      <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 9.5, color: color.ink60, textTransform: "uppercase", letterSpacing: "0.35px" }}>
        {label}
      </p>
      <p style={{ margin: "2px 0 0", fontFamily: font.mono, fontWeight: 700, fontSize: 16, color: color.ink }}>
        {value}
      </p>
    </div>
  );
}

export default function LeadSets() {
  const { setId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const scope = setId ?? "all";
  const isCustomSet = scope !== "all" && scope !== "unassigned";

  const [searchInput, setSearchInput] = useState("");
  const debouncedSearch = useDebounced(searchInput, 250);
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [filterSpec, setFilterSpec] = useState<LeadFilterSpec>(EMPTY_FILTER_SPEC);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [sortBy, setSortBy] = useState<LeadSortBy>("scraped_at");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [allMatchingSelected, setAllMatchingSelected] = useState(false);
  const [selectingAll, setSelectingAll] = useState(false);
  const [notice, setNotice] = useState<{ tone: "green" | "pink" | "yellow"; text: string } | null>(null);

  // Modals / Drawer
  const [createOpen, setCreateOpen] = useState(false);
  const [editingSet, setEditingSet] = useState<LeadSetDetail | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<LeadSetDetail | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [mergeOpen, setMergeOpen] = useState(false);
  const [splitOpen, setSplitOpen] = useState(false);
  const [addModalMode, setAddModalMode] = useState<"add" | "move" | null>(null);
  const [bulkTagOpen, setBulkTagOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [drawerLead, setDrawerLead] = useState<{ jobId: string; leadId: string } | null>(null);

  const serializedFilterSpec = useMemo(() => serializeFilterSpec(filterSpec), [filterSpec]);

  // Clear selections and reset page when switching views or changing filters
  useEffect(() => {
    setSelectedIds(new Set());
    setAllMatchingSelected(false);
    setPage(1);
  }, [scope, debouncedSearch, filters, serializedFilterSpec]);

  const showNotice = (text: string, tone: "green" | "pink" | "yellow" = "green") => {
    setNotice({ text, tone });
  };

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["lead-sets"] });
    queryClient.invalidateQueries({ queryKey: ["lead-set-detail"] });
    queryClient.invalidateQueries({ queryKey: ["lead-set-leads"] });
    queryClient.invalidateQueries({ queryKey: ["lead-set-facets"] });
  };

  // Queries
  const setsQuery = useQuery({
    queryKey: ["lead-sets"],
    queryFn: () => api.get<LeadSetsResponse>("/api/lead-sets/"),
  });

  const detailQuery = useQuery({
    queryKey: ["lead-set-detail", scope],
    queryFn: () => api.get<LeadSetDetail>(`/api/lead-sets/${scope}`),
    enabled: isCustomSet,
  });

  const facetsQuery = useQuery({
    queryKey: ["lead-set-facets", scope],
    queryFn: () =>
      api.get<LeadFacets>(
        `/api/lead-sets/facets${scope !== "all" ? `?set_id=${encodeURIComponent(scope)}` : ""}`,
      ),
  });

  const leadsQueryParams = useMemo(
    () =>
      buildLeadQueryParams(scope, debouncedSearch, filters, filterSpec, {
        sort_by: sortBy,
        sort_dir: sortDir,
        page: String(page),
        page_size: String(pageSize),
      }).toString(),
    [scope, debouncedSearch, filters, filterSpec, sortBy, sortDir, page, pageSize],
  );

  const leadsQuery = useQuery({
    queryKey: ["lead-set-leads", leadsQueryParams],
    queryFn: () => api.get<Page<LeadRow>>(`/api/lead-sets/leads?${leadsQueryParams}`),
    placeholderData: (prev) => prev,
  });

  const sets = setsQuery.data?.items ?? [];
  const summary = setsQuery.data?.summary;
  const activeSet = isCustomSet ? detailQuery.data ?? sets.find((s) => s.id === scope) ?? null : null;
  const facets = facetsQuery.data;
  const leads = leadsQuery.data?.items ?? [];
  const total = leadsQuery.data?.total ?? 0;

  // Quick mutations
  const addSingleMutation = useMutation({
    mutationFn: ({ leadId, targetSetId }: { leadId: string; targetSetId: string }) =>
      api.post(`/api/lead-sets/${targetSetId}/members`, { resultIds: [leadId] }),
    onSuccess: () => {
      refreshAll();
      showNotice("Lead added to Set (strictly deduplicated).");
    },
    onError: (e) => showNotice(e instanceof ApiError ? e.message : "Failed to add lead", "pink"),
  });

  const removeMembersMutation = useMutation({
    mutationFn: ({ targetSetId, resultIds }: { targetSetId: string; resultIds: string[] }) =>
      api.post<RemoveMembersResponse>(`/api/lead-sets/${targetSetId}/members/remove`, {
        resultIds,
      }),
    onSuccess: (res) => {
      clearSelection();
      refreshAll();
      showNotice(`Removed ${res.removed} lead${res.removed === 1 ? "" : "s"} from "${res.set.name}".`, "yellow");
    },
    onError: (e) => showNotice(e instanceof ApiError ? e.message : "Failed to remove leads", "pink"),
  });

  const bulkUpdateMutation = useMutation({
    mutationFn: (body: {
      resultIds: string[];
      status?: LeadStatus;
      suppressed?: boolean;
      addTags?: string[];
      removeTags?: string[];
      setTags?: string[];
    }) => api.post<{ updated: number }>("/api/lead-sets/leads/bulk", body),
    onSuccess: (res) => {
      setBulkTagOpen(false);
      refreshAll();
      showNotice(`Updated ${res.updated} lead${res.updated === 1 ? "" : "s"}.`);
    },
    onError: (e) => showNotice(e instanceof ApiError ? e.message : "Bulk update failed", "pink"),
  });

  const clearSelection = () => {
    setSelectedIds(new Set());
    setAllMatchingSelected(false);
  };

  const handleSelectAllFiltered = async () => {
    if (total === 0 || selectingAll) return;
    setSelectingAll(true);
    try {
      const qs = buildLeadQueryParams(scope, debouncedSearch, filters, filterSpec).toString();
      const res = await api.get<LeadIdsResponse>(`/api/lead-sets/leads/ids?${qs}`);
      setSelectedIds(new Set(res.ids));
      setAllMatchingSelected(!res.truncated && res.ids.length === res.total);
      if (res.truncated) {
        showNotice(
          `Selected first ${res.ids.length.toLocaleString()} of ${res.total.toLocaleString()} matching leads (safety cap).`,
          "yellow",
        );
      }
    } catch (e) {
      showNotice(e instanceof ApiError ? e.message : "Failed to select all matching leads", "pink");
    } finally {
      setSelectingAll(false);
    }
  };

  const handleExport = async (format: ExportFormat, columns: ExportColumnGroup[]) => {
    const extras: Record<string, string> = {
      format,
      sort_by: sortBy,
      sort_dir: sortDir,
    };
    if (format !== "kml" && columns.length > 0) {
      extras.columns = columns.join(",");
    }
    // When every lead matching the active filter is selected, omit result_ids
    // so exports with thousands of leads never hit URL length limits.
    if (selectedIds.size > 0 && !allMatchingSelected) {
      extras.result_ids = Array.from(selectedIds).join(",");
    }
    const qs = buildLeadQueryParams(scope, debouncedSearch, filters, filterSpec, extras).toString();
    const baseName =
      scope === "unassigned"
        ? "unassigned-leads"
        : activeSet
          ? activeSet.name.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-|-$/g, "") || "lead-set"
          : "all-leads";
    await api.download(`/api/lead-sets/export?${qs}`, `${baseName}.${format}`);
    showNotice(`Exported ${selectedIds.size > 0 ? selectedIds.size.toLocaleString() : total.toLocaleString()} leads as .${format.toUpperCase()}.`);
  };

  const handleSortChange = (nextKey: LeadSortBy) => {
    if (nextKey === sortBy) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(nextKey);
      setSortDir(nextKey === "name" || nextKey === "category" || nextKey === "city" ? "asc" : "desc");
    }
  };

  const completeRules = useMemo(() => getCompleteRules(filterSpec), [filterSpec]);

  const activeFilterCount = useMemo(() => {
    let n = completeRules.length;
    if (filters.jobIds.length > 0) n++;
    if (filters.category) n++;
    if (filters.city) n++;
    if (filters.state) n++;
    if (filters.status) n++;
    if (filters.sentiment) n++;
    if (filters.tag) n++;
    if (filters.minRating) n++;
    if (filters.minReviews) n++;
    if (filters.suppressed !== "include") n++;
    if (filters.hasEmail !== null) n++;
    if (filters.hasPhone !== null) n++;
    if (filters.hasMobile !== null) n++;
    if (filters.hasWebsite !== null) n++;
    if (filters.hasAddress !== null) n++;
    if (filters.hasDecisionMaker !== null) n++;
    if (filters.hasSocials !== null) n++;
    if (filters.isUnclaimed !== null) n++;
    if (filters.scrapedAfter) n++;
    if (filters.scrapedBefore) n++;
    return n;
  }, [filters, completeRules.length]);

  const hasAnyFilter = activeFilterCount > 0 || searchInput.trim().length > 0;

  type TriFilterKey =
    | "hasEmail"
    | "hasPhone"
    | "hasMobile"
    | "hasWebsite"
    | "hasAddress"
    | "hasDecisionMaker"
    | "hasSocials"
    | "isUnclaimed";

  const cycleTriFilter = (key: TriFilterKey) =>
    setFilters((prev) => {
      const cur = prev[key];
      const next: TriState = cur === null ? true : cur === true ? false : null;
      return { ...prev, [key]: next };
    });

  const toggleJobFilter = (jobId: string) =>
    setFilters((prev) => ({
      ...prev,
      jobIds: prev.jobIds.includes(jobId)
        ? prev.jobIds.filter((id) => id !== jobId)
        : [...prev.jobIds, jobId],
    }));

  // ------------------------------------------------------------ Sets Section (Top Panel)

  const setsPanel = (
    <div
      style={{
        width: "100%",
        boxSizing: "border-box",
        background: color.white,
        border: `3px solid ${color.ink}`,
        boxShadow: shadow.sm,
        display: "flex",
        flexDirection: "column",
      }}
    >
      <div
        style={{
          padding: "10px 14px",
          borderBottom: `2px solid ${color.ink}`,
          background: color.sand,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 10,
          flexWrap: "wrap",
        }}
      >
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontFamily: font.head, fontSize: 13, color: color.ink, letterSpacing: "0.3px" }}>
          <LayersIcon sx={{ fontSize: 16 }} /> LEAD SETS ({sets.length})
        </span>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          {sets.length >= 2 && (
            <NeoButton variant="secondary" size="sm" onClick={() => setMergeOpen(true)}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                <MergeTypeIcon sx={{ fontSize: 15 }} /> Merge Sets
              </span>
            </NeoButton>
          )}
          <NeoButton variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <AddIcon sx={{ fontSize: 15 }} /> New Set
            </span>
          </NeoButton>
        </div>
      </div>

      {/* System views + Custom sets */}
      <div style={{ padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 9.5, color: color.ink60, textTransform: "uppercase", minWidth: 80 }}>
            Explore
          </span>
          {[
            { key: "all", label: "All Leads", count: summary?.allLeadsCount ?? 0, swatch: color.ink },
            { key: "unassigned", label: "Unassigned", count: summary?.unassignedCount ?? 0, swatch: color.sand },
          ].map((item) => {
            const active = scope === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => navigate(item.key === "all" ? "/lead-sets" : `/lead-sets/${item.key}`)}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 8,
                  padding: "7px 10px",
                  border: `2px solid ${active ? color.ink : color.rule}`,
                  background: active ? color.yellow : color.white,
                  boxShadow: active ? `2px 2px 0px ${color.ink}` : "none",
                  cursor: "pointer",
                  textAlign: "left",
                }}
              >
                <span style={{ width: 10, height: 10, background: item.swatch, border: `1.5px solid ${color.ink}`, flexShrink: 0 }} />
                <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 12.5, color: color.ink, whiteSpace: "nowrap" }}>
                  {item.label}
                </span>
                <span style={{ fontFamily: font.mono, fontWeight: 700, fontSize: 11, color: color.ink }}>
                  {item.count.toLocaleString()}
                </span>
              </button>
            );
          })}
        </div>

        <div
          style={{
            borderTop: `1px solid ${color.rule}`,
            paddingTop: 10,
            display: "flex",
            alignItems: "center",
            gap: 8,
            flexWrap: "wrap",
          }}
        >
          <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 9.5, color: color.ink60, textTransform: "uppercase", minWidth: 80 }}>
            Custom Sets
          </span>
          {sets.length === 0 ? (
            <p style={{ margin: 0, fontFamily: font.body, fontSize: 11.5, color: color.ink60 }}>
              No sets yet. Create one to group & dedupe leads across jobs.
            </p>
          ) : (
            sets.map((s) => {
              const active = scope === s.id;
              const cm = setColorMeta(s.color);
              return (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => navigate(`/lead-sets/${s.id}`)}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 8,
                    padding: "7px 10px",
                    border: `2px solid ${active ? color.ink : color.rule}`,
                    background: active ? cm.bg : color.white,
                    boxShadow: active ? `2px 2px 0px ${color.ink}` : "none",
                    cursor: "pointer",
                    textAlign: "left",
                    maxWidth: 260,
                  }}
                >
                  <span
                    style={{
                      width: 11,
                      height: 11,
                      background: cm.bg,
                      border: `2px solid ${color.ink}`,
                      flexShrink: 0,
                    }}
                  />
                  <span
                    style={{
                      fontFamily: font.body,
                      fontWeight: 700,
                      fontSize: 12.5,
                      color: active ? cm.fg : color.ink,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {s.name}
                  </span>
                  <span
                    style={{
                      fontFamily: font.mono,
                      fontWeight: 700,
                      fontSize: 10.5,
                      padding: "1px 5px",
                      border: `1.5px solid ${color.ink}`,
                      background: color.white,
                      color: color.ink,
                      flexShrink: 0,
                    }}
                  >
                    {s.leadsCount.toLocaleString()}
                  </span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );

  // ------------------------------------------------------------ Header Meta

  const title =
    scope === "all"
      ? "All Leads"
      : scope === "unassigned"
        ? "Unassigned Leads"
        : activeSet?.name ?? "Lead Set";

  const activeColorMeta = activeSet ? setColorMeta(activeSet.color) : null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20, width: "100%", minWidth: 0 }}>
      {/* Top Section: Header, Sets Switcher, KPIs, Notices & Filters */}
      <section style={{ display: "flex", flexDirection: "column", gap: 16, width: "100%", minWidth: 0 }}>
        {/* Header */}
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            gap: 12,
            flexWrap: "wrap",
          }}
        >
          <div style={{ minWidth: 0 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              {activeColorMeta && (
                <span
                  style={{
                    width: 16,
                    height: 16,
                    background: activeColorMeta.bg,
                    border: `3px solid ${color.ink}`,
                    display: "inline-block",
                    flexShrink: 0,
                  }}
                />
              )}
              <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 22, color: color.ink }}>
                {title}
              </h1>
            </div>
            <p style={{ margin: "6px 0 0", fontFamily: font.body, fontSize: 13, color: color.ink60 }}>
              {activeSet?.description ||
                (scope === "all"
                  ? "Browse, filter, expand, and organize leads collected across all your scraping jobs."
                  : scope === "unassigned"
                    ? "Leads that do not belong to any custom Lead Set yet."
                    : "Strictly deduplicated custom Lead Set — newest scraped record wins.")}
            </p>
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            {activeSet && (
              <>
                <NeoButton variant="primary" size="sm" onClick={() => setImportOpen(true)}>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <AddIcon sx={{ fontSize: 15 }} /> Import from Jobs
                  </span>
                </NeoButton>
                <NeoButton
                  variant="secondary"
                  size="sm"
                  onClick={() => setEditingSet(detailQuery.data ?? { ...activeSet, stats: { total: activeSet.leadsCount, withEmail: 0, withPhone: 0, withMobile: 0, withWebsite: 0, withDecisionMaker: 0, unclaimed: 0, avgRating: null, jobBreakdown: [] } })}
                >
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <EditIcon sx={{ fontSize: 14 }} /> Edit
                  </span>
                </NeoButton>
                <NeoButton
                  variant="destructive"
                  size="sm"
                  onClick={() => setDeleteTarget(detailQuery.data ?? { ...activeSet, stats: { total: activeSet.leadsCount, withEmail: 0, withPhone: 0, withMobile: 0, withWebsite: 0, withDecisionMaker: 0, unclaimed: 0, avgRating: null, jobBreakdown: [] } })}
                >
                  <DeleteOutlineIcon sx={{ fontSize: 16 }} />
                </NeoButton>
              </>
            )}
            <NeoButton
              variant={activeSet ? "secondary" : "primary"}
              size="sm"
              disabled={total === 0}
              onClick={() => setExportOpen(true)}
            >
              <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                <FileDownloadIcon sx={{ fontSize: 15 }} /> Export
              </span>
            </NeoButton>
          </div>
        </div>

        {/* Lead Sets Switcher */}
        {setsPanel}

        {/* KPI strip */}
        {isCustomSet && detailQuery.data ? (
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <KpiChip label="Unique Leads" value={detailQuery.data.stats.total.toLocaleString()} />
            <KpiChip label="With Email" value={detailQuery.data.stats.withEmail.toLocaleString()} />
            <KpiChip label="With Phone" value={detailQuery.data.stats.withPhone.toLocaleString()} />
            <KpiChip label="Decision Maker" value={detailQuery.data.stats.withDecisionMaker.toLocaleString()} />
            <KpiChip label="Unclaimed" value={detailQuery.data.stats.unclaimed.toLocaleString()} />
            <KpiChip
              label="Avg Rating"
              value={detailQuery.data.stats.avgRating != null ? `★ ${detailQuery.data.stats.avgRating.toFixed(1)}` : "—"}
            />
            <KpiChip label="Source Jobs" value={String(detailQuery.data.stats.jobBreakdown.length)} />
          </div>
        ) : (
          summary && (
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <KpiChip label="Total Leads" value={summary.allLeadsCount.toLocaleString()} />
              <KpiChip label="Unassigned" value={summary.unassignedCount.toLocaleString()} />
              <KpiChip label="Lead Sets" value={String(summary.setsCount)} />
              <KpiChip label="Jobs" value={String(summary.jobsCount)} />
            </div>
          )
        )}

        {/* Notice banner */}
        {notice && (
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 10,
              padding: "10px 14px",
              border: `2px solid ${color.ink}`,
              background:
                notice.tone === "green"
                  ? color.green
                  : notice.tone === "pink"
                    ? color.pink
                    : color.yellow,
              color: color.ink,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 12.5,
            }}
          >
            <span>{notice.text}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              style={{ border: "none", background: "transparent", color: "inherit", cursor: "pointer", padding: 0 }}
            >
              <CloseIcon sx={{ fontSize: 16 }} />
            </button>
          </div>
        )}

        {/* API errors */}
        {(setsQuery.isError || leadsQuery.isError) && (
          <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
            {leadsQuery.error instanceof ApiError
              ? leadsQuery.error.message
              : setsQuery.error instanceof ApiError
                ? setsQuery.error.message
                : "Could not load Lead Sets data from the API server."}
          </InlineWarning>
        )}

        {/* Filter Toolbar */}
        <div
          style={{
            background: color.white,
            border: `3px solid ${color.ink}`,
            boxShadow: shadow.sm,
            padding: 12,
            display: "flex",
            flexDirection: "column",
            gap: 10,
          }}
        >
          {/* Search + Advanced Toggle */}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <div style={{ position: "relative", flex: 1, minWidth: 220 }}>
              <SearchIcon
                sx={{
                  position: "absolute",
                  left: 10,
                  top: "50%",
                  transform: "translateY(-50%)",
                  fontSize: 17,
                  color: color.ink60,
                  pointerEvents: "none",
                }}
              />
              <input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search business, category, email, phone, decision maker, city, tag…"
                style={{ ...inputStyle, paddingLeft: 34, height: 38 }}
              />
            </div>

            <button
              type="button"
              onClick={() => setAdvancedOpen((v) => !v)}
              style={{
                height: 38,
                padding: "0 12px",
                border: `2px solid ${color.ink}`,
                background: advancedOpen || activeFilterCount > 0 ? color.yellow : color.white,
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11.5,
                textTransform: "uppercase",
                cursor: "pointer",
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                color: color.ink,
              }}
            >
              <FilterListIcon sx={{ fontSize: 16 }} />
              Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}
            </button>

            {(activeFilterCount > 0 || searchInput.trim() || filterSpec.rules.length > 0) && (
              <button
                type="button"
                onClick={() => {
                  setFilters(EMPTY_FILTERS);
                  setFilterSpec(EMPTY_FILTER_SPEC);
                  setSearchInput("");
                }}
                style={{
                  height: 38,
                  padding: "0 10px",
                  border: `2px solid ${color.ink}`,
                  background: color.sand,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  textTransform: "uppercase",
                  cursor: "pointer",
                  color: color.ink,
                }}
              >
                Clear All
              </button>
            )}
          </div>

          {/* Quick 3-State Presence Filter Pills (Click: Has → Missing → Off) */}
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            <span
              title="Click a chip once for Has, twice for Missing, three times to clear"
              style={{
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 9.5,
                color: color.ink60,
                textTransform: "uppercase",
                marginRight: 2,
              }}
            >
              Quick (Has / Missing):
            </span>
            {(
              [
                ["hasWebsite", "Website", "Website", "No Website"],
                ["hasAddress", "Address", "Address", "No Address"],
                ["hasEmail", "Email", "Email", "No Email"],
                ["hasPhone", "Phone", "Phone", "No Phone"],
                ["hasMobile", "Mobile", "Mobile", "No Mobile"],
                ["hasDecisionMaker", "Decision Maker", "Decision Maker", "No Decision Maker"],
                ["hasSocials", "Socials", "Socials", "No Socials"],
                ["isUnclaimed", "Unclaimed GBP", "Unclaimed", "Claimed GBP"],
              ] as [TriFilterKey, string, string, string][]
            ).map(([key, offLabel, trueLabel, falseLabel]) => {
              const val = filters[key];
              const bg = val === true ? color.ink : val === false ? color.pink : color.white;
              const fg = val === true ? color.white : color.ink;
              const label = val === true ? `✓ ${trueLabel}` : val === false ? `✕ ${falseLabel}` : offLabel;
              return (
                <button
                  key={key}
                  type="button"
                  title="Click to cycle: Any → Has → Missing → Any"
                  onClick={() => cycleTriFilter(key)}
                  style={{
                    height: 26,
                    padding: "0 10px",
                    border: `2px solid ${color.ink}`,
                    background: bg,
                    color: fg,
                    fontFamily: font.body,
                    fontWeight: 700,
                    fontSize: 10.5,
                    textTransform: "uppercase",
                    cursor: "pointer",
                  }}
                >
                  {label}
                </button>
              );
            })}
          </div>

          {/* Active Custom Rule Chips (visible even when Filters drawer is collapsed) */}
          {!advancedOpen && completeRules.length > 0 && (
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
              <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 9.5, color: color.ink60, textTransform: "uppercase" }}>
                Rules ({filterSpec.match === "any" ? "ANY / OR" : "ALL / AND"}):
              </span>
              {completeRules.map((rule) => (
                <span
                  key={rule.id}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 5,
                    height: 24,
                    padding: "0 6px 0 8px",
                    border: `2px solid ${color.ink}`,
                    background: color.yellow,
                    color: color.ink,
                    fontFamily: font.body,
                    fontWeight: 700,
                    fontSize: 10.5,
                  }}
                >
                  {formatRuleChip(rule)}
                  <button
                    type="button"
                    aria-label={`Remove rule ${formatRuleChip(rule)}`}
                    onClick={() =>
                      setFilterSpec((prev) => ({
                        ...prev,
                        rules: prev.rules.filter((r) => r.id !== rule.id),
                      }))
                    }
                    style={{
                      border: "none",
                      background: "transparent",
                      color: color.ink,
                      cursor: "pointer",
                      display: "grid",
                      placeItems: "center",
                      padding: 0,
                    }}
                  >
                    <CloseIcon sx={{ fontSize: 13 }} />
                  </button>
                </span>
              ))}
              <button
                type="button"
                onClick={() => setAdvancedOpen(true)}
                style={{
                  height: 24,
                  padding: "0 8px",
                  border: `1.5px dashed ${color.ink}`,
                  background: color.white,
                  color: color.ink,
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 10,
                  cursor: "pointer",
                }}
              >
                Edit Rules
              </button>
            </div>
          )}

          {/* Collapsible Advanced Filters: Custom Rules Builder + Facets */}
          {advancedOpen && (
            <div style={{ borderTop: `2px solid ${color.rule}`, paddingTop: 12, display: "flex", flexDirection: "column", gap: 16 }}>
              <LeadFilterBuilder
                spec={filterSpec}
                onChange={setFilterSpec}
                facets={facets}
              />

              <div
                style={{
                  borderTop: `2px solid ${color.rule}`,
                  paddingTop: 12,
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(175px, 1fr))",
                  gap: 10,
                }}
              >
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Category
                </label>
                <input
                  list="ls-categories"
                  value={filters.category}
                  onChange={(e) => setFilters((f) => ({ ...f, category: e.target.value }))}
                  placeholder="Any category"
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
                <datalist id="ls-categories">
                  {(facets?.categories ?? []).map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  City
                </label>
                <input
                  list="ls-cities"
                  value={filters.city}
                  onChange={(e) => setFilters((f) => ({ ...f, city: e.target.value }))}
                  placeholder="Any city"
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
                <datalist id="ls-cities">
                  {(facets?.cities ?? []).map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  State
                </label>
                <input
                  list="ls-states"
                  value={filters.state}
                  onChange={(e) => setFilters((f) => ({ ...f, state: e.target.value }))}
                  placeholder="Any state"
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
                <datalist id="ls-states">
                  {(facets?.states ?? []).map((s) => (
                    <option key={s} value={s} />
                  ))}
                </datalist>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Status
                </label>
                <select
                  value={filters.status}
                  onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value }))}
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                >
                  <option value="">All statuses</option>
                  <option value="open">Open</option>
                  <option value="claimed">Claimed</option>
                  <option value="closed">Closed</option>
                </select>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Sentiment
                </label>
                <select
                  value={filters.sentiment}
                  onChange={(e) => setFilters((f) => ({ ...f, sentiment: e.target.value }))}
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                >
                  <option value="">All sentiments</option>
                  {(facets?.sentiments ?? ["Positive", "Neutral", "Mixed", "Negative"]).map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Tag
                </label>
                <input
                  list="ls-tags"
                  value={filters.tag}
                  onChange={(e) => setFilters((f) => ({ ...f, tag: e.target.value }))}
                  placeholder="Any tag"
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
                <datalist id="ls-tags">
                  {(facets?.tags ?? []).map((t) => (
                    <option key={t} value={t} />
                  ))}
                </datalist>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Min Rating
                </label>
                <input
                  type="number"
                  min={0}
                  max={5}
                  step={0.1}
                  value={filters.minRating}
                  onChange={(e) => setFilters((f) => ({ ...f, minRating: e.target.value }))}
                  placeholder="e.g. 4.2"
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Min Reviews
                </label>
                <input
                  type="number"
                  min={0}
                  value={filters.minReviews}
                  onChange={(e) => setFilters((f) => ({ ...f, minReviews: e.target.value }))}
                  placeholder="e.g. 20"
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Suppressed
                </label>
                <select
                  value={filters.suppressed}
                  onChange={(e) =>
                    setFilters((f) => ({
                      ...f,
                      suppressed: e.target.value as Filters["suppressed"],
                    }))
                  }
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                >
                  <option value="include">Include all</option>
                  <option value="exclude">Hide suppressed</option>
                  <option value="only">Suppressed only</option>
                </select>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Scraped After
                </label>
                <input
                  type="date"
                  value={filters.scrapedAfter}
                  onChange={(e) => setFilters((f) => ({ ...f, scrapedAfter: e.target.value }))}
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
              </div>
              <div>
                <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 4 }}>
                  Scraped Before
                </label>
                <input
                  type="date"
                  value={filters.scrapedBefore}
                  onChange={(e) => setFilters((f) => ({ ...f, scrapedBefore: e.target.value }))}
                  style={{ ...inputStyle, padding: "6px 8px", fontSize: 12 }}
                />
              </div>

              {/* Source Jobs multi-select chips */}
              {(facets?.jobs ?? []).length > 0 && (
                <div style={{ gridColumn: "1 / -1" }}>
                  <label style={{ display: "block", fontSize: 10, fontWeight: 700, fontFamily: font.body, textTransform: "uppercase", marginBottom: 6 }}>
                    Filter by Source Jobs
                  </label>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    {facets!.jobs.map((job) => {
                      const active = filters.jobIds.includes(job.id);
                      return (
                        <button
                          key={job.id}
                          type="button"
                          onClick={() => toggleJobFilter(job.id)}
                          style={{
                            padding: "4px 9px",
                            border: `2px solid ${color.ink}`,
                            background: active ? color.blue : color.white,
                            color: active ? color.white : color.ink,
                            fontFamily: font.body,
                            fontWeight: 700,
                            fontSize: 11,
                            cursor: "pointer",
                          }}
                        >
                          {active ? "✓ " : ""}
                          {job.name || `Job #${job.id.slice(0, 6)}`} ({job.leadsCount})
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
              </div>
            </div>
          )}
        </div>

      </section>

      {/* Bottom Section: Full-width Table */}
      <section style={{ display: "flex", flexDirection: "column", gap: 12, width: "100%", minWidth: 0 }}>
        {/* Contextual Bulk Action Bar */}
        {selectedIds.size > 0 && (
          <div
            style={{
              background: color.yellow,
              border: `3px solid ${color.ink}`,
              boxShadow: shadow.sm,
              padding: "10px 14px",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 10,
              flexWrap: "wrap",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <span style={{ fontFamily: font.head, fontSize: 13, color: color.ink }}>
                {selectedIds.size.toLocaleString()} SELECTED
                {total > 0 && (
                  <span style={{ fontFamily: font.mono, fontWeight: 700, fontSize: 11, color: color.ink60, marginLeft: 6 }}>
                    of {total.toLocaleString()} matching
                  </span>
                )}
              </span>
              <button
                type="button"
                onClick={clearSelection}
                style={{
                  border: "none",
                  background: "transparent",
                  fontFamily: font.body,
                  fontWeight: 700,
                  fontSize: 11,
                  textDecoration: "underline",
                  cursor: "pointer",
                  color: color.ink,
                }}
              >
                Clear
              </button>
            </div>

            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              <NeoButton variant="primary" size="sm" onClick={() => setAddModalMode("add")}>
                + Add to Set
              </NeoButton>
              {activeSet && (
                <>
                  <NeoButton variant="secondary" size="sm" onClick={() => setAddModalMode("move")}>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                      <DriveFileMoveIcon sx={{ fontSize: 15 }} /> Move
                    </span>
                  </NeoButton>
                  <NeoButton variant="secondary" size="sm" onClick={() => setSplitOpen(true)}>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                      <CallSplitIcon sx={{ fontSize: 15 }} /> Split to New Set
                    </span>
                  </NeoButton>
                  <NeoButton
                    variant="destructive"
                    size="sm"
                    loading={removeMembersMutation.isPending}
                    onClick={() =>
                      removeMembersMutation.mutate({
                        targetSetId: activeSet.id,
                        resultIds: Array.from(selectedIds),
                      })
                    }
                  >
                    Remove
                  </NeoButton>
                </>
              )}
              <NeoButton variant="secondary" size="sm" onClick={() => setBulkTagOpen(true)}>
                Tag
              </NeoButton>
              <NeoButton
                variant="secondary"
                size="sm"
                onClick={() =>
                  bulkUpdateMutation.mutate({
                    resultIds: Array.from(selectedIds),
                    status: "claimed",
                  })
                }
              >
                Mark Claimed
              </NeoButton>
              <NeoButton
                variant="secondary"
                size="sm"
                onClick={() =>
                  bulkUpdateMutation.mutate({
                    resultIds: Array.from(selectedIds),
                    suppressed: true,
                  })
                }
              >
                Suppress
              </NeoButton>
              <NeoButton variant="secondary" size="sm" onClick={() => setExportOpen(true)}>
                Export Selected
              </NeoButton>
            </div>
          </div>
        )}

        {/* Expandable Leads Table */}
        <LeadExpandableTable
          leads={leads}
          loading={leadsQuery.isLoading}
          total={total}
          page={page}
          pageSize={pageSize}
          sortBy={sortBy}
          sortDir={sortDir}
          selectedIds={selectedIds}
          allSets={sets}
          activeSetId={scope}
          onToggleSelect={(id) =>
            setSelectedIds((prev) => {
              const next = new Set(prev);
              if (next.has(id)) {
                next.delete(id);
                setAllMatchingSelected(false);
              } else {
                next.add(id);
              }
              return next;
            })
          }
          onToggleSelectAllPage={() =>
            setSelectedIds((prev) => {
              const next = new Set(prev);
              const allIn = leads.length > 0 && leads.every((r) => next.has(r.id));
              if (allIn) {
                leads.forEach((r) => next.delete(r.id));
                setAllMatchingSelected(false);
              } else {
                leads.forEach((r) => next.add(r.id));
              }
              return next;
            })
          }
          allFilteredSelected={allMatchingSelected && total > 0 && selectedIds.size === total}
          selectingAll={selectingAll}
          hasActiveFilters={hasAnyFilter}
          onSelectAllFiltered={handleSelectAllFiltered}
          onClearSelection={clearSelection}
          onSortChange={handleSortChange}
          onPageChange={setPage}
          onPageSizeChange={(sz) => {
            setPageSize(sz);
            setPage(1);
          }}
          onOpenDrawer={(lead) => setDrawerLead({ jobId: lead.jobId, leadId: lead.id })}
          onAddLeadToSet={(leadId, targetSetId) =>
            addSingleMutation.mutate({ leadId, targetSetId })
          }
          onRemoveLeadFromSet={(leadId, targetSetId) =>
            removeMembersMutation.mutate({ targetSetId, resultIds: [leadId] })
          }
          onQuickStatus={(lead, status) =>
            bulkUpdateMutation.mutate({ resultIds: [lead.id], status })
          }
          onToggleSuppress={(lead) =>
            bulkUpdateMutation.mutate({
              resultIds: [lead.id],
              suppressed: !lead.suppressed,
            })
          }
        />
      </section>

      {/* Modals */}
      {createOpen && (
        <SetFormModal
          onClose={() => setCreateOpen(false)}
          onSaved={(created) => {
            refreshAll();
            showNotice(`Created Set "${created.name}".`);
            navigate(`/lead-sets/${created.id}`);
          }}
        />
      )}

      {editingSet && (
        <SetFormModal
          editing={editingSet}
          onClose={() => setEditingSet(null)}
          onSaved={(updated) => {
            refreshAll();
            showNotice(`Updated Set "${updated.name}".`);
          }}
        />
      )}

      {deleteTarget && (
        <DeleteSetModal
          leadSet={deleteTarget}
          onClose={() => setDeleteTarget(null)}
          onDeleted={() => {
            refreshAll();
            showNotice(`Deleted Set "${deleteTarget.name}". Underlying leads were kept.`, "yellow");
            navigate("/lead-sets");
          }}
        />
      )}

      {importOpen && activeSet && (
        <ImportFromJobsModal
          targetSet={activeSet}
          jobs={facets?.jobs ?? []}
          onClose={() => setImportOpen(false)}
          onImported={(res) => {
            refreshAll();
            showNotice(formatMergeStats(res, "Imported"));
          }}
        />
      )}

      {mergeOpen && (
        <MergeSetsModal
          sets={sets}
          onClose={() => setMergeOpen(false)}
          onMerged={(res) => {
            refreshAll();
            const msg = formatMergeStats(res.mergeStats, "Merged");
            showNotice(
              res.deletedSources > 0
                ? `${msg} · ${res.deletedSources} source Set${res.deletedSources === 1 ? "" : "s"} removed.`
                : msg,
            );
            navigate(`/lead-sets/${res.targetSet.id}`);
          }}
        />
      )}

      {splitOpen && activeSet && (
        <SplitSetModal
          sourceSet={activeSet}
          selectedIds={Array.from(selectedIds)}
          onClose={() => setSplitOpen(false)}
          onSplit={(res) => {
            clearSelection();
            refreshAll();
            showNotice(
              `Created "${res.newSet.name}" with ${res.newSet.leadsCount} lead${res.newSet.leadsCount === 1 ? "" : "s"}${res.removedFromSource > 0 ? ` (separated from "${res.sourceSet.name}")` : " (copied)"}.`,
            );
          }}
        />
      )}

      {addModalMode && (
        <AddToSetModal
          sets={sets}
          resultIds={Array.from(selectedIds)}
          sourceSet={activeSet}
          mode={addModalMode}
          onClose={() => setAddModalMode(null)}
          onDone={(msg) => {
            clearSelection();
            refreshAll();
            showNotice(msg);
          }}
        />
      )}

      {bulkTagOpen && (
        <BulkTagModal
          selectedCount={selectedIds.size}
          loading={bulkUpdateMutation.isPending}
          onClose={() => setBulkTagOpen(false)}
          onSubmit={({ mode, tags }) => {
            bulkUpdateMutation.mutate({
              resultIds: Array.from(selectedIds),
              ...(mode === "add"
                ? { addTags: tags }
                : mode === "remove"
                  ? { removeTags: tags }
                  : { setTags: tags }),
            });
          }}
        />
      )}

      {exportOpen && (
        <ExportLeadsModal
          scopeLabel={selectedIds.size > 0 ? `${selectedIds.size} selected leads` : title}
          rowCount={selectedIds.size > 0 ? selectedIds.size : total}
          onClose={() => setExportOpen(false)}
          onExport={handleExport}
        />
      )}

      {drawerLead && (
        <LeadDetailDrawer
          jobId={drawerLead.jobId}
          leadId={drawerLead.leadId}
          onClose={() => {
            setDrawerLead(null);
            refreshAll();
          }}
        />
      )}
    </div>
  );
}
