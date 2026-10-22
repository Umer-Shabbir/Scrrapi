// Reusable Follow-Up Tasks queue used on /automations/tasks and inside AutomationEditor.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import OpenInNewIcon from "@mui/icons-material/OpenInNew";
import ReplayIcon from "@mui/icons-material/Replay";
import SkipNextIcon from "@mui/icons-material/SkipNext";
import { marketingApi } from "../../api/marketing";
import type { FollowUpTask, FollowUpTaskPlatform, FollowUpTaskStatus } from "../../types";
import { color, font, shadow, textColor } from "../../theme/neobrutalist";
import NeoButton from "../neo/NeoButton";
import { SkeletonCard } from "../neo/Skeleton";

const PLATFORM_BG: Record<FollowUpTaskPlatform, string> = {
  linkedin: "#93c5fd",
  instagram: "#f9a8d4",
  facebook: "#a5b4fc",
  twitter: "#e5e7eb",
  other: color.sand,
};

function isSafeHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export default function TasksListView({ automationId }: { automationId?: string }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<FollowUpTaskStatus | "">("open");
  const [platform, setPlatform] = useState<FollowUpTaskPlatform | "">("");
  const [search, setSearch] = useState("");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const { data, isLoading } = useQuery({
    queryKey: ["marketing-tasks", automationId ?? "all", status, platform, search],
    queryFn: () =>
      marketingApi.listTasks({
        automationId,
        status,
        platform,
        q: search,
        pageSize: 100,
      }),
    refetchInterval: 20_000,
  });

  const refresh = () => qc.invalidateQueries({ queryKey: ["marketing-tasks"] });

  const updateMut = useMutation({
    mutationFn: ({ id, nextStatus }: { id: string; nextStatus: FollowUpTaskStatus }) =>
      marketingApi.updateTask(id, { status: nextStatus }),
    onSuccess: refresh,
  });

  const bulkMut = useMutation({
    mutationFn: (nextStatus: FollowUpTaskStatus) =>
      marketingApi.bulkUpdateTasks(Array.from(selected), nextStatus),
    onSuccess: () => {
      setSelected(new Set());
      refresh();
    },
  });

  const deleteMut = useMutation({
    mutationFn: (id: string) => marketingApi.deleteTask(id),
    onSuccess: refresh,
  });

  const items = data?.items ?? [];

  const copyScript = async (t: FollowUpTask) => {
    try {
      await navigator.clipboard.writeText(t.messageText || "");
      setCopiedId(t.id);
      setTimeout(() => setCopiedId((prev) => (prev === t.id ? null : prev)), 1500);
    } catch {
      // Clipboard blocked in some non-HTTPS contexts
    }
  };

  const toggleSelect = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {/* Filters */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", justifyContent: "space-between" }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
          {(["open", "done", "skipped", ""] as const).map((st) => (
            <button
              key={st || "all"}
              type="button"
              onClick={() => setStatus(st)}
              style={{
                minHeight: 32,
                border: `2.5px solid ${color.ink}`,
                background: status === st ? color.yellow : color.white,
                color: status === st ? color.onAccent : color.ink,
                padding: "5px 10px",
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11.5,
                cursor: "pointer",
                textTransform: "uppercase",
              }}
            >
              {st || "All"}
              {st === "open" && (data?.openCount ?? 0) > 0 ? ` (${data!.openCount})` : ""}
            </button>
          ))}
          <select
            value={platform}
            onChange={(e) => setPlatform(e.target.value as FollowUpTaskPlatform | "")}
            style={{
              border: `2.5px solid ${color.ink}`,
              background: color.white,
              padding: "5px 8px",
              fontFamily: font.body,
              fontSize: 12,
            }}
          >
            <option value="">All platforms</option>
            <option value="linkedin">LinkedIn</option>
            <option value="instagram">Instagram</option>
            <option value="facebook">Facebook</option>
            <option value="twitter">X / Twitter</option>
            <option value="other">Other</option>
          </select>
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search lead, message…"
            style={{
              border: `2.5px solid ${color.ink}`,
              background: color.white,
              padding: "5px 10px",
              fontFamily: font.body,
              fontSize: 12.5,
              width: 220,
            }}
          />
        </div>

        {selected.size > 0 && (
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span style={{ fontFamily: font.mono, fontSize: 11 }}>{selected.size} selected</span>
            <NeoButton size="sm" variant="primary" onClick={() => bulkMut.mutate("done")}>
              Mark Done
            </NeoButton>
            <NeoButton size="sm" variant="secondary" onClick={() => bulkMut.mutate("skipped")}>
              Skip
            </NeoButton>
          </div>
        )}
      </div>

      {isLoading ? (
        <SkeletonCard />
      ) : items.length === 0 ? (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: color.white,
            boxShadow: shadow.sm,
            padding: 28,
            textAlign: "center",
            fontFamily: font.body,
            fontSize: 13.5,
            color: color.ink60,
          }}
        >
          No follow-up tasks match this filter. Add a <strong>Social DM / Task</strong> node to an
          automation to populate manual outreach tasks with pre-filled social links.
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {items.map((t) => (
            <div
              key={t.id}
              style={{
                border: `3px solid ${color.ink}`,
                background: color.white,
                boxShadow: shadow.sm,
                padding: 14,
                display: "flex",
                flexDirection: "column",
                gap: 8,
              }}
            >
              <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <input
                    type="checkbox"
                    checked={selected.has(t.id)}
                    onChange={() => toggleSelect(t.id)}
                  />
                  <span
                    style={{
                      border: `2px solid ${color.ink}`,
                      background: PLATFORM_BG[t.platform] || color.sand,
                      color: color.onAccent,
                      padding: "1px 7px",
                      fontFamily: font.mono,
                      fontSize: 11,
                      fontWeight: 700,
                      textTransform: "uppercase",
                    }}
                  >
                    {t.platform}
                  </span>
                  <strong style={{ fontFamily: font.body, fontSize: 14, color: color.ink }}>
                    {t.title}
                  </strong>
                  {t.leadName && (
                    <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                      · {t.leadName}
                      {t.leadCity ? ` (${t.leadCity})` : ""}
                    </span>
                  )}
                  {!automationId && t.automationName && (
                    <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                      · {t.automationName}
                    </span>
                  )}
                </div>

                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {t.targetUrl && isSafeHttpUrl(t.targetUrl) && (
                    <a
                      href={t.targetUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{
                        border: `2px solid ${color.ink}`,
                        background: color.blue,
                        color: color.onAccent,
                        padding: "4px 8px",
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 11,
                        textDecoration: "none",
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 4,
                      }}
                    >
                      Open Profile <OpenInNewIcon sx={{ fontSize: 13 }} />
                    </a>
                  )}
                  {t.messageText && (
                    <NeoButton
                      size="sm"
                      variant="secondary"
                      onClick={() => copyScript(t)}
                    >
                      <ContentCopyIcon sx={{ fontSize: 13, mr: 0.4 }} />
                      {copiedId === t.id ? "Copied!" : "Copy DM"}
                    </NeoButton>
                  )}
                  {t.status === "open" ? (
                    <>
                      <NeoButton
                        size="sm"
                        variant="primary"
                        onClick={() => updateMut.mutate({ id: t.id, nextStatus: "done" })}
                      >
                        <CheckCircleIcon sx={{ fontSize: 14, mr: 0.4 }} />
                        Done
                      </NeoButton>
                      <NeoButton
                        size="sm"
                        variant="secondary"
                        onClick={() => updateMut.mutate({ id: t.id, nextStatus: "skipped" })}
                      >
                        <SkipNextIcon sx={{ fontSize: 14, mr: 0.4 }} />
                        Skip
                      </NeoButton>
                    </>
                  ) : (
                    <NeoButton
                      size="sm"
                      variant="secondary"
                      onClick={() => updateMut.mutate({ id: t.id, nextStatus: "open" })}
                    >
                      <ReplayIcon sx={{ fontSize: 14, mr: 0.4 }} />
                      Reopen
                    </NeoButton>
                  )}
                  <button
                    type="button"
                    aria-label="Delete task"
                    onClick={() => deleteMut.mutate(t.id)}
                    style={{
                      border: `2px solid ${color.ink}`,
                      background: color.white,
                      color: textColor.pink,
                      padding: "4px 6px",
                      cursor: "pointer",
                    }}
                  >
                    <DeleteOutlineIcon sx={{ fontSize: 15 }} />
                  </button>
                </div>
              </div>

              {t.messageText && (
                <pre
                  style={{
                    margin: 0,
                    padding: "8px 10px",
                    border: `2px solid ${color.ink}`,
                    background: color.sand,
                    fontFamily: font.body,
                    fontSize: 12.5,
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                  }}
                >
                  {t.messageText}
                </pre>
              )}

              {(t.notes || t.dueAt || t.apiError) && (
                <div style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60, display: "flex", gap: 12, flexWrap: "wrap" }}>
                  {t.dueAt && <span>Due: {t.dueAt.slice(0, 10)}</span>}
                  {t.notes && <span>Note: {t.notes}</span>}
                  {t.apiError && <span style={{ color: textColor.pink }}>API error: {t.apiError}</span>}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
