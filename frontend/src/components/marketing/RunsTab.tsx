// Runs & Leads tab inside the Automation Editor: per-lead enrollment table + timeline drawer.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import CloseIcon from "@mui/icons-material/Close";
import ReplayIcon from "@mui/icons-material/Replay";
import StopIcon from "@mui/icons-material/Stop";
import { marketingApi } from "../../api/marketing";
import type { Automation, EnrollmentStatus } from "../../types";
import { color, font, scrim, shadow, textColor } from "../../theme/neobrutalist";
import NeoButton from "../neo/NeoButton";

const ENR_FILL: Record<EnrollmentStatus, string> = {
  pending: color.sand,
  active: color.blue,
  waiting: color.yellow,
  replied: color.green,
  bounced: color.pink,
  suppressed: color.sand,
  completed: color.green,
  failed: color.pink,
  stopped: color.sand,
};

export default function RunsTab({ automation }: { automation: Automation }) {
  const qc = useQueryClient();
  const [statusFilter, setStatusFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [selectedEnrId, setSelectedEnrId] = useState<string | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["marketing-enrollments", automation.id, statusFilter, search],
    queryFn: () =>
      marketingApi.listEnrollments(automation.id, { status: statusFilter, q: search, pageSize: 100 }),
    refetchInterval: 10_000,
  });

  const { data: timeline } = useQuery({
    queryKey: ["marketing-timeline", automation.id, selectedEnrId],
    queryFn: () => marketingApi.getEnrollmentTimeline(automation.id, selectedEnrId!),
    enabled: Boolean(selectedEnrId),
  });

  const actionMut = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "stop" | "retry" }) =>
      action === "stop"
        ? marketingApi.stopEnrollment(automation.id, id)
        : marketingApi.retryEnrollment(automation.id, id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-enrollments", automation.id] });
      qc.invalidateQueries({ queryKey: ["marketing-automation", automation.id] });
      if (selectedEnrId) {
        qc.invalidateQueries({ queryKey: ["marketing-timeline", automation.id, selectedEnrId] });
      }
    },
  });

  const nodeLabel = (nodeId: string | null) => {
    if (!nodeId) return "—";
    const found = (automation.graph?.nodes ?? []).find((n) => n.id === nodeId);
    return found ? String(found.data?.label || found.type) : nodeId;
  };

  const stats = automation.stats;
  const items = data?.items ?? [];
  const showEmailMetrics = Boolean(
    automation.hasEmailNodes ||
    (automation.graph?.nodes ?? []).some((n) => n.type === "send_gmail" || n.type === "send_smtp") ||
    (stats?.emailsSent ?? 0) > 0 ||
    (stats?.replied ?? 0) > 0 ||
    (stats?.bounced ?? 0) > 0,
  );

  return (
    <div style={{ padding: 24, overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 16 }}>
      {/* KPI row */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))", gap: 10 }}>
        {[
          { k: "Enrolled", v: stats?.total ?? 0, bg: color.white },
          { k: "Running", v: (stats?.pending ?? 0) + (stats?.active ?? 0) + (stats?.waiting ?? 0), bg: color.yellow },
          { k: "Steps Run", v: stats?.stepsExecuted ?? 0, bg: color.blue },
          { k: "Enriched", v: stats?.stepsEnriched ?? 0, bg: color.green },
          { k: "Completed", v: stats?.completed ?? 0, bg: color.green },
          { k: "Failed", v: stats?.failed ?? 0, bg: color.pink },
          { k: "Suppressed", v: stats?.suppressed ?? 0, bg: color.sand },
          ...(showEmailMetrics
            ? [
                { k: "Emails Sent", v: stats?.emailsSent ?? 0, bg: color.yellow },
                { k: "Replied", v: stats?.replied ?? 0, bg: color.green },
                { k: "Bounced", v: stats?.bounced ?? 0, bg: color.pink },
              ]
            : []),
        ].map((item) => {
          const isAccent = item.bg !== color.white && item.bg !== color.sand;
          return (
            <div key={item.k} style={{ border: `3px solid ${color.ink}`, background: item.bg, padding: "8px 12px" }}>
              <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: isAccent ? color.onAccent : color.ink60 }}>
                {item.k}
              </div>
              <div style={{ fontFamily: font.head, fontSize: 22, color: isAccent ? color.onAccent : color.ink, fontVariantNumeric: "tabular-nums" }}>
                {item.v}
              </div>
            </div>
          );
        })}
      </div>

      {/* Filters */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search lead name, email, city..."
          style={{
            border: `3px solid ${color.ink}`,
            background: color.white,
            padding: "7px 10px",
            fontFamily: font.body,
            fontSize: 13,
            minWidth: 260,
          }}
        />
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          style={{
            border: `3px solid ${color.ink}`,
            background: color.white,
            padding: "7px 10px",
            fontFamily: font.body,
            fontSize: 13,
          }}
        >
          <option value="all">All statuses</option>
          <option value="pending">Pending</option>
          <option value="active">Active</option>
          <option value="waiting">Waiting</option>
          <option value="replied">Replied</option>
          <option value="bounced">Bounced</option>
          <option value="suppressed">Suppressed</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
          <option value="stopped">Stopped</option>
        </select>
      </div>

      {/* Table */}
      <div style={{ border: `3px solid ${color.ink}`, background: color.white, overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse", fontFamily: font.body, fontSize: 12.5 }}>
          <thead>
            <tr style={{ background: color.sand, borderBottom: `3px solid ${color.ink}`, textAlign: "left" }}>
              {["Lead", "Email", "Status", "Current Step", "Queue", "Next Action", "Attempts", "Error", "Actions"].map((h) => (
                <th key={h} scope="col" style={{ padding: "8px 10px", fontSize: 11, textTransform: "uppercase", letterSpacing: "0.4px" }}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr>
                <td colSpan={9} style={{ padding: 20, textAlign: "center" }}>Loading…</td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={9} style={{ padding: 24, textAlign: "center", color: color.ink60 }}>
                  No leads enrolled yet. Start the automation or click <strong>Run Now</strong>.
                </td>
              </tr>
            ) : (
              items.map((enr) => (
                <tr
                  key={enr.id}
                  onClick={() => setSelectedEnrId(enr.id)}
                  style={{ borderBottom: `1.5px solid ${color.rule}`, cursor: "pointer" }}
                >
                  <td style={{ padding: "8px 10px", fontWeight: 700 }}>{enr.leadName || "Unnamed"}</td>
                  <td style={{ padding: "8px 10px", fontFamily: font.mono, fontSize: 11.5 }}>{enr.recipientEmail || "—"}</td>
                  <td style={{ padding: "8px 10px" }}>
                    <span
                      style={{
                        border: `2px solid ${color.ink}`,
                        background: ENR_FILL[enr.status] ?? color.sand,
                        color: enr.status === "active" ? color.white : color.ink,
                        padding: "1px 6px",
                        fontSize: 11,
                        fontWeight: 700,
                        textTransform: "uppercase",
                      }}
                    >
                      {enr.status}
                    </span>
                  </td>
                  <td style={{ padding: "8px 10px", fontFamily: font.mono, fontSize: 11 }}>{nodeLabel(enr.currentNodeId)}</td>
                  <td style={{ padding: "8px 10px", fontFamily: font.mono, fontSize: 11 }}>
                    {enr.queueState ? (
                      <span
                        style={{
                          border: `1.5px solid ${color.ink}`,
                          background:
                            enr.queueState === "outbox"
                              ? color.yellow
                              : enr.queueState === "in_batch"
                                ? color.blue
                                : enr.queueState === "waiting_node"
                                  ? color.orange
                                  : color.sand,
                          color: enr.queueState === "in_batch" ? color.white : color.ink,
                          padding: "1px 5px",
                          fontWeight: 700,
                          textTransform: "uppercase",
                        }}
                      >
                        {enr.queueState === "outbox"
                          ? `OUTBOX${enr.queuedBatchSeq ? ` #${enr.queuedBatchSeq}` : ""}`
                          : enr.queueState === "in_batch"
                            ? `BATCH${enr.queuedBatchSeq ? ` #${enr.queuedBatchSeq}` : ""}`
                            : enr.queueState === "waiting_node"
                              ? "TIMER"
                              : "INBOX"}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td style={{ padding: "8px 10px", fontFamily: font.mono, fontSize: 11 }}>
                    {enr.nextExecuteAt ? new Date(enr.nextExecuteAt + "Z").toLocaleString() : "—"}
                  </td>
                  <td style={{ padding: "8px 10px", fontFamily: font.mono }}>{enr.attempts}</td>
                  <td style={{ padding: "8px 10px", color: textColor.pink, fontSize: 11, maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {enr.lastError || ""}
                  </td>
                  <td style={{ padding: "8px 10px" }} onClick={(e) => e.stopPropagation()}>
                    <div style={{ display: "flex", gap: 4 }}>
                      {(enr.status === "pending" || enr.status === "active" || enr.status === "waiting") && (
                        <button
                          type="button"
                          title="Stop lead"
                          aria-label="Stop lead"
                          onClick={() => actionMut.mutate({ id: enr.id, action: "stop" })}
                          style={{ border: `2px solid ${color.ink}`, background: color.pink, color: color.onAccent, minWidth: 28, minHeight: 28, padding: "2px 6px", cursor: "pointer", display: "grid", placeItems: "center" }}
                        >
                          <StopIcon sx={{ fontSize: 13 }} />
                        </button>
                      )}
                      {(enr.status === "failed" || enr.status === "stopped") && (
                        <button
                          type="button"
                          title="Retry lead"
                          aria-label="Retry lead"
                          onClick={() => actionMut.mutate({ id: enr.id, action: "retry" })}
                          style={{ border: `2px solid ${color.ink}`, background: color.yellow, color: color.onAccent, minWidth: 28, minHeight: 28, padding: "2px 6px", cursor: "pointer", display: "grid", placeItems: "center" }}
                        >
                          <ReplayIcon sx={{ fontSize: 13 }} />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Timeline Slide-Over */}
      {selectedEnrId && (
        <div
          onClick={() => setSelectedEnrId(null)}
          style={{ position: "fixed", inset: 0, background: scrim, zIndex: 1350, display: "flex", justifyContent: "flex-end" }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "min(540px, 95vw)",
              background: color.bg,
              borderLeft: `3px solid ${color.ink}`,
              boxShadow: shadow.lg,
              height: "100%",
              overflowY: "auto",
              padding: 20,
              display: "flex",
              flexDirection: "column",
              gap: 16,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div>
                <h3 style={{ margin: 0, fontFamily: font.head, fontSize: 20 }}>
                  {timeline?.enrollment.leadName || "Lead Timeline"}
                </h3>
                <div style={{ fontFamily: font.mono, fontSize: 11.5, color: color.ink60 }}>
                  {timeline?.enrollment.recipientEmail || "No email"} · {timeline?.enrollment.status}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSelectedEnrId(null)}
                style={{ border: `2px solid ${color.ink}`, background: color.white, width: 30, height: 30, display: "grid", placeItems: "center", cursor: "pointer" }}
              >
                <CloseIcon sx={{ fontSize: 16 }} />
              </button>
            </div>

            <div>
              <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", marginBottom: 8 }}>
                Execution Steps
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {(timeline?.steps ?? []).map((s) => (
                  <div key={s.id} style={{ border: `2px solid ${color.ink}`, background: color.white, padding: 8 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                      <span><strong>{s.outcome.toUpperCase()}</strong> ({s.nodeType})</span>
                      <span>{new Date(s.createdAt + "Z").toLocaleString()}</span>
                    </div>
                    <div style={{ fontFamily: font.body, fontSize: 12.5, marginTop: 2 }}>{s.summary}</div>
                  </div>
                ))}
              </div>
            </div>

            {(timeline?.messages.length ?? 0) > 0 && (
              <div>
                <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", marginBottom: 8 }}>
                  Emails Exchanged
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {timeline!.messages.map((m) => (
                    <div
                      key={m.id}
                      style={{
                        border: `2.5px solid ${color.ink}`,
                        background:
                          m.direction === "inbound"
                            ? color.green
                            : m.direction === "bounce"
                              ? color.pink
                              : color.white,
                        padding: 10,
                      }}
                    >
                      <div style={{ fontFamily: font.mono, fontSize: 11, fontWeight: 700 }}>
                        {m.direction.toUpperCase()} · {m.status.toUpperCase()} · {new Date(m.sentAt + "Z").toLocaleString()}
                      </div>
                      <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 13, marginTop: 4 }}>
                        {m.subject}
                      </div>
                      {m.error && <div style={{ color: textColor.pink, fontSize: 11.5 }}>{m.error}</div>}
                      <pre style={{ margin: "6px 0 0", whiteSpace: "pre-wrap", fontFamily: font.body, fontSize: 12 }}>
                        {m.bodyText || ""}
                      </pre>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div style={{ marginTop: "auto", display: "flex", justifyContent: "flex-end" }}>
              <NeoButton size="sm" variant="secondary" onClick={() => setSelectedEnrId(null)}>
                Close
              </NeoButton>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
