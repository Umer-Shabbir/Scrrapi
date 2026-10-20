// Modals for creating/editing, importing from jobs, merging, splitting,
// adding/moving, bulk tagging, exporting, and deleting Lead Sets.

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import NeoButton from "../neo/NeoButton";
import NeoCheckbox from "../neo/NeoCheckbox";
import InlineWarning from "../neo/InlineWarning";
import { api, ApiError } from "../../api/client";
import { color, font } from "../../theme/neobrutalist";
import { EXPORT_COLUMN_GROUPS } from "../../types";
import type {
  AddMembersResponse,
  CreateLeadSetResponse,
  ExportColumnGroup,
  ExportFormat,
  LeadFacetJob,
  LeadSet,
  LeadSetColor,
  MergeSetsResponse,
  MoveMembersResponse,
  SplitSetResponse,
} from "../../types";
import {
  LEAD_SET_COLOR_OPTIONS,
  NeoModal,
  inputStyle,
  labelStyle,
  setColorMeta,
} from "./leadSetColors";

function ColorPicker({
  value,
  onChange,
}: {
  value: LeadSetColor;
  onChange: (next: LeadSetColor) => void;
}) {
  return (
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
      {LEAD_SET_COLOR_OPTIONS.map((opt) => {
        const selected = value === opt.key;
        return (
          <button
            key={opt.key}
            type="button"
            onClick={() => onChange(opt.key)}
            title={opt.label}
            aria-label={opt.label}
            style={{
              height: 30,
              padding: "0 10px",
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              background: opt.bg,
              color: opt.fg,
              border: `3px solid ${color.ink}`,
              boxShadow: selected ? `3px 3px 0px ${color.ink}` : "none",
              transform: selected ? "translate(-1px, -1px)" : "none",
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11,
              textTransform: "uppercase",
              cursor: "pointer",
            }}
          >
            {selected ? "✓ " : ""}
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

// ------------------------------------------------------------ Create / Edit Set

export function SetFormModal({
  editing,
  onClose,
  onSaved,
}: {
  editing?: LeadSet | null;
  onClose: () => void;
  onSaved: (set: LeadSet, isNew: boolean) => void;
}) {
  const [name, setName] = useState(editing?.name ?? "");
  const [description, setDescription] = useState(editing?.description ?? "");
  const [setColor, setSetColor] = useState<LeadSetColor>(editing?.color ?? "yellow");

  const mutation = useMutation({
    mutationFn: () =>
      editing
        ? api.patch<LeadSet>(`/api/lead-sets/${editing.id}`, {
            name: name.trim(),
            description: description.trim(),
            color: setColor,
          })
        : api.post<CreateLeadSetResponse>("/api/lead-sets/", {
            name: name.trim(),
            description: description.trim() || null,
            color: setColor,
          }),
    onSuccess: (data) => {
      onSaved(data, !editing);
      onClose();
    },
  });

  return (
    <NeoModal title={editing ? "Edit Lead Set" : "New Lead Set"} onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!name.trim()) return;
          mutation.mutate();
        }}
        style={{ display: "flex", flexDirection: "column", gap: 14 }}
      >
        <div>
          <label style={labelStyle}>Set Name</label>
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Austin Plumbers — High Score"
            style={inputStyle}
            maxLength={255}
            required
          />
        </div>
        <div>
          <label style={labelStyle}>Description (optional)</label>
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Notes about this list, outreach campaign, or criteria..."
            rows={3}
            style={{ ...inputStyle, resize: "vertical" }}
            maxLength={1000}
          />
        </div>
        <div>
          <label style={labelStyle}>Color Label</label>
          <ColorPicker value={setColor} onChange={setSetColor} />
        </div>
        {mutation.isError && (
          <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
            {mutation.error instanceof ApiError ? mutation.error.message : "Failed to save lead set"}
          </InlineWarning>
        )}
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, paddingTop: 4 }}>
          <NeoButton variant="secondary" size="sm" onClick={onClose}>
            Cancel
          </NeoButton>
          <NeoButton
            type="submit"
            variant="primary"
            size="sm"
            loading={mutation.isPending}
            disabled={!name.trim()}
          >
            {editing ? "Save Changes" : "Create Set"}
          </NeoButton>
        </div>
      </form>
    </NeoModal>
  );
}

// ------------------------------------------------------------ Import From Jobs

export function ImportFromJobsModal({
  targetSet,
  jobs,
  onClose,
  onImported,
}: {
  targetSet: LeadSet;
  jobs: LeadFacetJob[];
  onClose: () => void;
  onImported: (res: AddMembersResponse) => void;
}) {
  const [selectedJobIds, setSelectedJobIds] = useState<Set<string>>(new Set());

  const toggle = (id: string) =>
    setSelectedJobIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const mutation = useMutation({
    mutationFn: () =>
      api.post<AddMembersResponse>(`/api/lead-sets/${targetSet.id}/members`, {
        jobIds: Array.from(selectedJobIds),
      }),
    onSuccess: (res) => {
      onImported(res);
      onClose();
    },
  });

  const selectedCount = jobs
    .filter((j) => selectedJobIds.has(j.id))
    .reduce((sum, j) => sum + j.leadsCount, 0);

  return (
    <NeoModal title={`Import from Jobs → ${targetSet.name}`} onClose={onClose} width={560}>
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
        Select one or more scraping jobs to add into <strong>{targetSet.name}</strong>. Duplicates
        across jobs are strictly deduplicated — only the newest scraped record is kept for each
        business.
      </p>

      <div
        style={{
          border: `2px solid ${color.ink}`,
          maxHeight: 280,
          overflowY: "auto",
          display: "flex",
          flexDirection: "column",
        }}
      >
        {jobs.length === 0 ? (
          <p style={{ margin: 0, padding: 20, fontFamily: font.body, fontSize: 12.5, color: color.ink60, textAlign: "center" }}>
            No jobs found.
          </p>
        ) : (
          jobs.map((job) => {
            const checked = selectedJobIds.has(job.id);
            return (
              <div
                key={job.id}
                onClick={() => toggle(job.id)}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                  padding: "10px 12px",
                  borderBottom: `1px solid ${color.rule}`,
                  background: checked ? color.sand : color.white,
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                  <NeoCheckbox checked={checked} />
                  <div style={{ minWidth: 0 }}>
                    <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 13, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {job.name || `Job #${job.id.slice(0, 8)}`}
                    </p>
                    <p style={{ margin: "2px 0 0", fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                      {job.source.toUpperCase()} · {new Date(job.createdAt).toLocaleDateString()} · {job.status}
                    </p>
                  </div>
                </div>
                <span
                  style={{
                    padding: "2px 8px",
                    border: `2px solid ${color.ink}`,
                    background: color.white,
                    fontFamily: font.mono,
                    fontWeight: 700,
                    fontSize: 11,
                    color: color.ink,
                    flexShrink: 0,
                  }}
                >
                  {job.leadsCount.toLocaleString()}
                </span>
              </div>
            );
          })
        )}
      </div>

      {mutation.isError && (
        <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
          {mutation.error instanceof ApiError ? mutation.error.message : "Failed to import jobs"}
        </InlineWarning>
      )}

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
        <span style={{ fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
          {selectedJobIds.size} job{selectedJobIds.size === 1 ? "" : "s"} · up to {selectedCount.toLocaleString()} rows
        </span>
        <div style={{ display: "flex", gap: 10 }}>
          <NeoButton variant="secondary" size="sm" onClick={onClose}>
            Cancel
          </NeoButton>
          <NeoButton
            variant="primary"
            size="sm"
            loading={mutation.isPending}
            disabled={selectedJobIds.size === 0}
            onClick={() => mutation.mutate()}
          >
            Import Leads
          </NeoButton>
        </div>
      </div>
    </NeoModal>
  );
}

// ------------------------------------------------------------ Merge Sets

export function MergeSetsModal({
  sets,
  initialSelectedIds,
  onClose,
  onMerged,
}: {
  sets: LeadSet[];
  initialSelectedIds?: string[];
  onClose: () => void;
  onMerged: (res: MergeSetsResponse) => void;
}) {
  const [sourceIds, setSourceIds] = useState<Set<string>>(
    new Set(initialSelectedIds ?? sets.slice(0, 2).map((s) => s.id)),
  );
  const [mode, setMode] = useState<"new" | "existing">("new");
  const [newName, setNewName] = useState("");
  const [description, setDescription] = useState("");
  const [setColor, setSetColor] = useState<LeadSetColor>("purple");
  const [targetSetId, setTargetSetId] = useState<string>(sets[0]?.id ?? "");
  const [deleteSources, setDeleteSources] = useState(false);

  const toggleSource = (id: string) =>
    setSourceIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const mutation = useMutation({
    mutationFn: () =>
      api.post<MergeSetsResponse>("/api/lead-sets/merge", {
        sourceSetIds: Array.from(sourceIds),
        targetSetId: mode === "existing" ? targetSetId : null,
        newName: mode === "new" ? newName.trim() : null,
        description: mode === "new" ? description.trim() || null : null,
        color: setColor,
        deleteSources,
      }),
    onSuccess: (res) => {
      onMerged(res);
      onClose();
    },
  });

  const canSubmit =
    sourceIds.size >= 2 && (mode === "new" ? newName.trim().length > 0 : Boolean(targetSetId));

  return (
    <NeoModal title="Merge Lead Sets" onClose={onClose} width={560}>
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
        Combine two or more Sets into a single deduplicated list. Duplicate businesses across Sets
        are automatically merged, keeping only the newest scraped record.
      </p>

      <div>
        <label style={labelStyle}>Source Sets (select at least 2)</label>
        <div style={{ border: `2px solid ${color.ink}`, maxHeight: 200, overflowY: "auto" }}>
          {sets.map((s) => {
            const checked = sourceIds.has(s.id);
            const cm = setColorMeta(s.color);
            return (
              <div
                key={s.id}
                onClick={() => toggleSource(s.id)}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  padding: "8px 12px",
                  borderBottom: `1px solid ${color.rule}`,
                  background: checked ? color.sand : color.white,
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <NeoCheckbox checked={checked} />
                  <span style={{ width: 12, height: 12, background: cm.bg, border: `2px solid ${color.ink}`, display: "inline-block" }} />
                  <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 13, color: color.ink }}>
                    {s.name}
                  </span>
                </div>
                <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                  {s.leadsCount.toLocaleString()} leads
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <div style={{ display: "flex", gap: 8 }}>
        {(["new", "existing"] as const).map((m) => (
          <button
            key={m}
            type="button"
            onClick={() => setMode(m)}
            style={{
              flex: 1,
              padding: "8px 12px",
              border: `2px solid ${color.ink}`,
              background: mode === m ? color.ink : color.white,
              color: mode === m ? color.white : color.ink,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11.5,
              textTransform: "uppercase",
              cursor: "pointer",
            }}
          >
            {m === "new" ? "Create New Merged Set" : "Merge into Existing Set"}
          </button>
        ))}
      </div>

      {mode === "new" ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div>
            <label style={labelStyle}>New Set Name</label>
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="e.g. Texas Combined Master"
              style={inputStyle}
            />
          </div>
          <div>
            <label style={labelStyle}>Description (optional)</label>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Combined outreach list..."
              style={inputStyle}
            />
          </div>
          <div>
            <label style={labelStyle}>Color Label</label>
            <ColorPicker value={setColor} onChange={setSetColor} />
          </div>
        </div>
      ) : (
        <div>
          <label style={labelStyle}>Target Set</label>
          <select
            value={targetSetId}
            onChange={(e) => setTargetSetId(e.target.value)}
            style={inputStyle}
          >
            {sets.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.leadsCount} leads)
              </option>
            ))}
          </select>
        </div>
      )}

      <div
        onClick={() => setDeleteSources((v) => !v)}
        style={{ display: "flex", alignItems: "center", gap: 10, cursor: "pointer" }}
      >
        <NeoCheckbox checked={deleteSources} />
        <span style={{ fontFamily: font.body, fontSize: 12.5, color: color.ink }}>
          Delete source Sets after merging (underlying scraped leads are never deleted)
        </span>
      </div>

      {mutation.isError && (
        <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
          {mutation.error instanceof ApiError ? mutation.error.message : "Failed to merge sets"}
        </InlineWarning>
      )}

      <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
        <NeoButton variant="secondary" size="sm" onClick={onClose}>
          Cancel
        </NeoButton>
        <NeoButton
          variant="primary"
          size="sm"
          loading={mutation.isPending}
          disabled={!canSubmit}
          onClick={() => mutation.mutate()}
        >
          Merge {sourceIds.size} Sets
        </NeoButton>
      </div>
    </NeoModal>
  );
}

// ------------------------------------------------------------ Split Set

export function SplitSetModal({
  sourceSet,
  selectedIds,
  onClose,
  onSplit,
}: {
  sourceSet: LeadSet;
  selectedIds: string[];
  onClose: () => void;
  onSplit: (res: SplitSetResponse) => void;
}) {
  const [name, setName] = useState(`${sourceSet.name} — Split`);
  const [description, setDescription] = useState("");
  const [setColor, setSetColor] = useState<LeadSetColor>("green");
  const [removeFromSource, setRemoveFromSource] = useState(true);

  const mutation = useMutation({
    mutationFn: () =>
      api.post<SplitSetResponse>(`/api/lead-sets/${sourceSet.id}/split`, {
        name: name.trim(),
        description: description.trim() || null,
        color: setColor,
        resultIds: selectedIds,
        removeFromSource,
      }),
    onSuccess: (res) => {
      onSplit(res);
      onClose();
    },
  });

  return (
    <NeoModal title={`Split ${selectedIds.length} Leads to New Set`} onClose={onClose}>
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
        Separate <strong>{selectedIds.length}</strong> selected lead
        {selectedIds.length === 1 ? "" : "s"} from <strong>{sourceSet.name}</strong> into a brand
        new Lead Set.
      </p>
      <div>
        <label style={labelStyle}>New Set Name</label>
        <input autoFocus value={name} onChange={(e) => setName(e.target.value)} style={inputStyle} />
      </div>
      <div>
        <label style={labelStyle}>Description (optional)</label>
        <input
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Why these leads were separated..."
          style={inputStyle}
        />
      </div>
      <div>
        <label style={labelStyle}>Color Label</label>
        <ColorPicker value={setColor} onChange={setSetColor} />
      </div>
      <div
        onClick={() => setRemoveFromSource((v) => !v)}
        style={{ display: "flex", alignItems: "center", gap: 10, cursor: "pointer" }}
      >
        <NeoCheckbox checked={removeFromSource} />
        <span style={{ fontFamily: font.body, fontSize: 12.5, color: color.ink }}>
          Remove these leads from <strong>{sourceSet.name}</strong> (true split vs. copy)
        </span>
      </div>
      {mutation.isError && (
        <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
          {mutation.error instanceof ApiError ? mutation.error.message : "Failed to split set"}
        </InlineWarning>
      )}
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
        <NeoButton variant="secondary" size="sm" onClick={onClose}>
          Cancel
        </NeoButton>
        <NeoButton
          variant="primary"
          size="sm"
          loading={mutation.isPending}
          disabled={!name.trim()}
          onClick={() => mutation.mutate()}
        >
          Split to New Set
        </NeoButton>
      </div>
    </NeoModal>
  );
}

// ------------------------------------------------------------ Add / Move to Set

export function AddToSetModal({
  sets,
  resultIds = [],
  jobIds = [],
  sourceSet,
  mode = "add",
  titleOverride,
  onClose,
  onDone,
}: {
  sets: LeadSet[];
  resultIds?: string[];
  jobIds?: string[];
  sourceSet?: LeadSet | null;
  mode?: "add" | "move";
  titleOverride?: string;
  onClose: () => void;
  onDone: (message: string, targetSet?: LeadSet) => void;
}) {
  const queryClient = useQueryClient();
  const availableSets = mode === "move" && sourceSet ? sets.filter((s) => s.id !== sourceSet.id) : sets;
  const [tab, setTab] = useState<"existing" | "new">(availableSets.length > 0 ? "existing" : "new");
  const [targetId, setTargetId] = useState(availableSets[0]?.id ?? "");
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newColor, setNewColor] = useState<LeadSetColor>("blue");

  const mutation = useMutation({
    mutationFn: async () => {
      if (tab === "new") {
        const created = await api.post<CreateLeadSetResponse>("/api/lead-sets/", {
          name: newName.trim(),
          description: newDesc.trim() || null,
          color: newColor,
          resultIds,
          jobIds,
        });
        if (mode === "move" && sourceSet && resultIds.length > 0) {
          await api.post(`/api/lead-sets/${sourceSet.id}/members/remove`, { resultIds });
        }
        return {
          set: created,
          added: created.mergeStats.added,
          replacedOlder: created.mergeStats.replacedOlder,
          skippedDuplicates: created.mergeStats.skippedDuplicates,
        };
      }
      if (mode === "move" && sourceSet) {
        const res = await api.post<MoveMembersResponse>(`/api/lead-sets/${sourceSet.id}/move`, {
          resultIds,
          targetSetId: targetId,
        });
        return {
          set: res.targetSet,
          added: res.added,
          replacedOlder: res.replacedOlder,
          skippedDuplicates: res.skippedDuplicates,
        };
      }
      const res = await api.post<AddMembersResponse>(`/api/lead-sets/${targetId}/members`, {
        resultIds,
        jobIds,
      });
      return {
        set: res.set,
        added: res.added,
        replacedOlder: res.replacedOlder,
        skippedDuplicates: res.skippedDuplicates,
      };
    },
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["lead-sets"] });
      queryClient.invalidateQueries({ queryKey: ["lead-set-leads"] });
      const parts = [
        `${mode === "move" ? "Moved" : "Added"} ${res.added.toLocaleString()} to "${res.set.name}"`,
      ];
      if (res.replacedOlder > 0) parts.push(`${res.replacedOlder} updated to newer scrape`);
      if (res.skippedDuplicates > 0) parts.push(`${res.skippedDuplicates} duplicates skipped`);
      onDone(parts.join(" · "), res.set);
      onClose();
    },
  });

  const targetCountLabel =
    jobIds.length > 0
      ? `all leads from ${jobIds.length} job${jobIds.length === 1 ? "" : "s"}`
      : `${resultIds.length} selected lead${resultIds.length === 1 ? "" : "s"}`;

  return (
    <NeoModal
      title={titleOverride ?? (mode === "move" ? "Move Leads to Set" : "Add Leads to Set")}
      onClose={onClose}
    >
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
        {mode === "move" && sourceSet
          ? `Move ${targetCountLabel} from "${sourceSet.name}" into another Set.`
          : `Add ${targetCountLabel} into a deduplicated Lead Set (newest scrape wins on duplicates).`}
      </p>

      <div style={{ display: "flex", gap: 8 }}>
        {(["existing", "new"] as const).map((t) => (
          <button
            key={t}
            type="button"
            disabled={t === "existing" && availableSets.length === 0}
            onClick={() => setTab(t)}
            style={{
              flex: 1,
              padding: "8px 12px",
              border: `2px solid ${color.ink}`,
              background: tab === t ? color.ink : color.white,
              color: tab === t ? color.white : availableSets.length === 0 && t === "existing" ? color.ink60 : color.ink,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11.5,
              textTransform: "uppercase",
              cursor: t === "existing" && availableSets.length === 0 ? "default" : "pointer",
            }}
          >
            {t === "existing" ? "Existing Set" : "Create New Set"}
          </button>
        ))}
      </div>

      {tab === "existing" ? (
        <div style={{ border: `2px solid ${color.ink}`, maxHeight: 220, overflowY: "auto" }}>
          {availableSets.map((s) => {
            const cm = setColorMeta(s.color);
            const selected = targetId === s.id;
            return (
              <div
                key={s.id}
                onClick={() => setTargetId(s.id)}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  padding: "9px 12px",
                  borderBottom: `1px solid ${color.rule}`,
                  background: selected ? color.yellow : color.white,
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <span style={{ width: 12, height: 12, background: cm.bg, border: `2px solid ${color.ink}` }} />
                  <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 13.5, color: selected ? color.onAccent : color.ink }}>
                    {s.name}
                  </span>
                </div>
                <span style={{ fontFamily: font.mono, fontSize: 11, color: selected ? color.onAccent : color.ink }}>
                  {s.leadsCount.toLocaleString()}
                </span>
              </div>
            );
          })}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div>
            <label style={labelStyle}>New Set Name</label>
            <input
              autoFocus
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="e.g. Priority Follow-Up"
              style={inputStyle}
            />
          </div>
          <div>
            <label style={labelStyle}>Description (optional)</label>
            <input
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              placeholder="Optional note..."
              style={inputStyle}
            />
          </div>
          <div>
            <label style={labelStyle}>Color Label</label>
            <ColorPicker value={newColor} onChange={setNewColor} />
          </div>
        </div>
      )}

      {mutation.isError && (
        <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
          {mutation.error instanceof ApiError ? mutation.error.message : "Operation failed"}
        </InlineWarning>
      )}

      <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
        <NeoButton variant="secondary" size="sm" onClick={onClose}>
          Cancel
        </NeoButton>
        <NeoButton
          variant="primary"
          size="sm"
          loading={mutation.isPending}
          disabled={tab === "new" ? !newName.trim() : !targetId}
          onClick={() => mutation.mutate()}
        >
          {mode === "move" ? "Move Leads" : "Add Leads"}
        </NeoButton>
      </div>
    </NeoModal>
  );
}

// ------------------------------------------------------------ Bulk Tag

export function BulkTagModal({
  selectedCount,
  onClose,
  onSubmit,
  loading,
}: {
  selectedCount: number;
  onClose: () => void;
  onSubmit: (payload: { mode: "add" | "remove" | "set"; tags: string[] }) => void;
  loading?: boolean;
}) {
  const [mode, setMode] = useState<"add" | "remove" | "set">("add");
  const [raw, setRaw] = useState("");

  const tags = raw
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);

  return (
    <NeoModal title={`Tag ${selectedCount} Selected Leads`} onClose={onClose} width={440}>
      <div style={{ display: "flex", gap: 6 }}>
        {(
          [
            ["add", "Add Tags"],
            ["remove", "Remove Tags"],
            ["set", "Replace All"],
          ] as const
        ).map(([m, label]) => (
          <button
            key={m}
            type="button"
            onClick={() => setMode(m)}
            style={{
              flex: 1,
              padding: "7px 8px",
              border: `2px solid ${color.ink}`,
              background: mode === m ? color.ink : color.white,
              color: mode === m ? color.white : color.ink,
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11,
              textTransform: "uppercase",
              cursor: "pointer",
            }}
          >
            {label}
          </button>
        ))}
      </div>
      <div>
        <label style={labelStyle}>Tags (comma-separated)</label>
        <input
          autoFocus
          value={raw}
          onChange={(e) => setRaw(e.target.value)}
          placeholder="vip, q1-outreach, needs-email"
          style={inputStyle}
        />
      </div>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
        <NeoButton variant="secondary" size="sm" onClick={onClose}>
          Cancel
        </NeoButton>
        <NeoButton
          variant="primary"
          size="sm"
          loading={loading}
          disabled={mode !== "set" && tags.length === 0}
          onClick={() => onSubmit({ mode, tags })}
        >
          Apply Tags
        </NeoButton>
      </div>
    </NeoModal>
  );
}

// ------------------------------------------------------------ Export Modal

export function ExportLeadsModal({
  scopeLabel,
  rowCount,
  onClose,
  onExport,
}: {
  scopeLabel: string;
  rowCount: number;
  onClose: () => void;
  onExport: (format: ExportFormat, columns: ExportColumnGroup[]) => Promise<void>;
}) {
  const [format, setFormat] = useState<ExportFormat>("csv");
  const [groups, setGroups] = useState<Set<ExportColumnGroup>>(
    new Set(EXPORT_COLUMN_GROUPS.map((g) => g.key)),
  );
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const toggleGroup = (key: ExportColumnGroup) =>
    setGroups((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const handleGo = async () => {
    setBusy(true);
    setErr(null);
    try {
      await onExport(format, Array.from(groups));
      onClose();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Export failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <NeoModal title="Export Leads" onClose={onClose} width={480}>
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
        Scope: <strong>{scopeLabel}</strong> ({rowCount.toLocaleString()} lead
        {rowCount === 1 ? "" : "s"}).
      </p>

      <div>
        <label style={labelStyle}>File Format</label>
        <div style={{ display: "flex", gap: 8 }}>
          {(["csv", "xlsx", "kml"] as ExportFormat[]).map((fmt) => (
            <button
              key={fmt}
              type="button"
              onClick={() => setFormat(fmt)}
              style={{
                flex: 1,
                padding: "9px 12px",
                border: `2px solid ${color.ink}`,
                background: format === fmt ? color.yellow : color.white,
                fontFamily: font.mono,
                fontWeight: 700,
                fontSize: 12,
                color: format === fmt ? color.onAccent : color.ink,
                textTransform: "uppercase",
                cursor: "pointer",
              }}
            >
              .{fmt}
            </button>
          ))}
        </div>
      </div>

      {format !== "kml" && (
        <div>
          <label style={labelStyle}>Column Groups</label>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {EXPORT_COLUMN_GROUPS.map((g) => {
              const checked = groups.has(g.key);
              return (
                <div
                  key={g.key}
                  onClick={() => toggleGroup(g.key)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                    padding: "8px 10px",
                    border: `2px solid ${color.ink}`,
                    background: checked ? color.sand : color.white,
                    cursor: "pointer",
                  }}
                >
                  <NeoCheckbox checked={checked} />
                  <div>
                    <p style={{ margin: 0, fontFamily: font.body, fontWeight: 700, fontSize: 12, color: color.ink }}>
                      {g.label}
                    </p>
                    <p style={{ margin: "2px 0 0", fontFamily: font.body, fontSize: 11, color: color.ink60 }}>
                      {g.fields}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {err && (
        <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
          {err}
        </InlineWarning>
      )}

      <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
        <NeoButton variant="secondary" size="sm" onClick={onClose}>
          Cancel
        </NeoButton>
        <NeoButton
          variant="primary"
          size="sm"
          loading={busy}
          disabled={format !== "kml" && groups.size === 0}
          onClick={handleGo}
        >
          Download .{format.toUpperCase()}
        </NeoButton>
      </div>
    </NeoModal>
  );
}

// ------------------------------------------------------------ Delete Set

export function DeleteSetModal({
  leadSet,
  onClose,
  onDeleted,
}: {
  leadSet: LeadSet;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const mutation = useMutation({
    mutationFn: () => api.del(`/api/lead-sets/${leadSet.id}`),
    onSuccess: () => {
      onDeleted();
      onClose();
    },
  });

  return (
    <NeoModal title="Delete Lead Set" onClose={onClose} width={440}>
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 13, color: color.ink }}>
        Delete <strong>{leadSet.name}</strong> ({leadSet.leadsCount.toLocaleString()} lead
        {leadSet.leadsCount === 1 ? "" : "s"})?
      </p>
      <p style={{ margin: 0, fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
        This only removes the Set and its memberships. All underlying scraped leads remain safely
        stored in their original Jobs and in <strong>All Leads</strong>.
      </p>
      {mutation.isError && (
        <InlineWarning tone="pink" fontSize={12} fontWeight={700}>
          {mutation.error instanceof ApiError ? mutation.error.message : "Failed to delete set"}
        </InlineWarning>
      )}
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
        <NeoButton variant="secondary" size="sm" onClick={onClose}>
          Cancel
        </NeoButton>
        <NeoButton
          variant="destructive"
          size="sm"
          loading={mutation.isPending}
          onClick={() => mutation.mutate()}
        >
          Delete Set
        </NeoButton>
      </div>
    </NeoModal>
  );
}
