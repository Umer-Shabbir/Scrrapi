import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import MarkEmailReadIcon from "@mui/icons-material/MarkEmailRead";
import SendIcon from "@mui/icons-material/Send";
import { marketingApi } from "../../api/marketing";
import type { MarketingInboxItem } from "../../types";
import { color, font, shadow } from "../../theme/neobrutalist";
import NeoButton from "../../components/neo/NeoButton";
import { SkeletonCard } from "../../components/neo/Skeleton";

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

export default function MarketingInbox() {
  const qc = useQueryClient();
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [channel, setChannel] = useState<"" | "email" | "whatsapp">("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<MarketingInboxItem | null>(null);
  const [replyText, setReplyText] = useState("");
  const [replyAccountId, setReplyAccountId] = useState("");
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["marketing-inbox", unreadOnly, channel, search],
    queryFn: () => marketingApi.listInbox({ unreadOnly, channel, q: search }),
    refetchInterval: 20_000,
  });

  const { data: accountsData } = useQuery({
    queryKey: ["marketing-accounts"],
    queryFn: marketingApi.listAccounts,
  });

  const { data: timeline } = useQuery({
    queryKey: ["marketing-timeline", selected?.automationId, selected?.enrollmentId],
    queryFn: () =>
      marketingApi.getEnrollmentTimeline(selected!.automationId, selected!.enrollmentId),
    enabled: Boolean(selected),
  });

  const markReadMut = useMutation({
    mutationFn: (id: string) => marketingApi.markInboxRead(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["marketing-inbox"] }),
  });

  const replyMut = useMutation({
    mutationFn: () =>
      marketingApi.replyInbox(selected!.enrollmentId, {
        bodyText: replyText.trim(),
        accountId: replyAccountId || selected?.accountId || undefined,
      }),
    onSuccess: () => {
      setReplyText("");
      setBanner({ kind: "ok", text: "Reply sent!" });
      qc.invalidateQueries({
        queryKey: ["marketing-timeline", selected?.automationId, selected?.enrollmentId],
      });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const items = data?.items ?? [];
  const accounts = accountsData?.items ?? [];

  const selectItem = (item: MarketingInboxItem) => {
    setSelected(item);
    setReplyAccountId(item.accountId ?? "");
    setBanner(null);
    if (!item.readAt) markReadMut.mutate(item.id);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "flex-end", gap: 12 }}>
        <div>
          <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 32, color: color.ink }}>
            REPLIES INBOX{" "}
            {(data?.unreadCount ?? 0) > 0 && (
              <span
                style={{
                  display: "inline-block",
                  border: `3px solid ${color.ink}`,
                  background: color.yellow,
                  padding: "2px 10px",
                  fontSize: 16,
                  verticalAlign: "middle",
                  marginLeft: 8,
                }}
              >
                {data?.unreadCount} UNREAD
              </span>
            )}
          </h1>
        </div>
      </div>

      {banner && (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: banner.kind === "ok" ? color.green : color.pink,
            padding: "8px 14px",
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 13,
            display: "flex",
            justifyContent: "space-between",
          }}
        >
          <span>{banner.text}</span>
          <button type="button" aria-label="Dismiss notification" onClick={() => setBanner(null)} style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, color: color.ink, padding: 4 }}>
            ✕
          </button>
        </div>
      )}

      <div className="neo-responsive-row" style={{ display: "flex", gap: 18, alignItems: "flex-start" }}>
        {/* Left List */}
        <div className="neo-responsive-fill" style={{ width: 340, flexShrink: 0, border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search replies..."
            aria-label="Search replies"
            style={{ ...inputStyle, padding: "6px 10px" }}
          />
          <div style={{ display: "flex", gap: 4 }}>
            {(["", "email", "whatsapp"] as const).map((ch) => (
              <button
                key={ch || "all"}
                type="button"
                onClick={() => setChannel(ch)}
                style={{
                  border: `2px solid ${color.ink}`,
                  background: channel === ch ? (ch === "whatsapp" ? "#4ade80" : color.yellow) : color.white,
                  color: channel === ch ? color.onAccent : color.ink,
                  padding: "3px 8px",
                  fontFamily: font.mono,
                  fontSize: 10.5,
                  fontWeight: 700,
                  cursor: "pointer",
                  textTransform: "uppercase",
                }}
              >
                {ch || "All"}
              </button>
            ))}
          </div>
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontFamily: font.body, fontSize: 12, cursor: "pointer" }}>
            <input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} />
            Unread only
          </label>
          {isLoading ? (
            <>
              <SkeletonCard height={72} />
              <SkeletonCard height={72} />
            </>
          ) : items.length === 0 ? (
            <div style={{ padding: 20, textAlign: "center", fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
              No replies detected yet. Gmail API &amp; IMAP pollers automatically pull lead replies here.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: "65vh", overflowY: "auto" }}>
              {items.map((item) => {
                const active = selected?.id === item.id;
                const unread = !item.readAt;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => selectItem(item)}
                    style={{
                      border: `2.5px solid ${color.ink}`,
                      background: active ? color.yellow : unread ? "var(--tint-unread)" : color.bg,
                      padding: "8px 10px",
                      textAlign: "left",
                      cursor: "pointer",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                      <strong style={{ fontFamily: font.body, fontSize: 13, color: active ? color.onAccent : color.ink }}>
                        {unread ? "● " : ""}
                        {item.leadName || item.senderEmail}
                      </strong>
                      <span style={{ fontFamily: font.mono, fontSize: 9.5, color: active ? "rgba(17,17,17,0.72)" : color.ink60 }}>
                        {new Date(item.receivedAt + "Z").toLocaleDateString()}
                      </span>
                    </div>
                    <div style={{ fontFamily: font.mono, fontSize: 10.5, color: active ? "rgba(17,17,17,0.72)" : color.ink60, display: "flex", gap: 6, alignItems: "center" }}>
                      {item.channel === "whatsapp" && (
                        <span
                          style={{
                            border: `1.5px solid ${color.ink}`,
                            background: "#4ade80",
                            color: color.onAccent,
                            padding: "0 4px",
                            fontSize: 9,
                            fontWeight: 700,
                          }}
                        >
                          WA
                        </span>
                      )}
                      <span>{item.automationName}</span>
                    </div>
                    <div style={{ fontFamily: font.body, fontSize: 12, color: active ? color.onAccent : color.ink, marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {item.subject || item.bodyText}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Right Thread */}
        <div style={{ flex: 1, minWidth: 0, border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, padding: 20, display: "flex", flexDirection: "column", gap: 14 }}>
          {!selected ? (
            <div style={{ padding: 48, textAlign: "center", fontFamily: font.body, fontSize: 13.5, color: color.ink60 }}>
              {items.length === 0
                ? "No replies to display yet. Replies from your connected email accounts will appear here automatically."
                : "Select a reply on the left to view the full email thread and respond."}
            </div>
          ) : (
            <>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", borderBottom: `2px solid ${color.rule}`, paddingBottom: 10 }}>
                <div>
                  <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 20 }}>
                    {selected.leadName || "Lead"}
                  </h2>
                  <div style={{ fontFamily: font.mono, fontSize: 11.5, color: color.ink60 }}>
                    {selected.senderEmail} · {selected.automationName}
                  </div>
                </div>
                {!selected.readAt && (
                  <NeoButton size="sm" variant="secondary" onClick={() => markReadMut.mutate(selected.id)}>
                    <MarkEmailReadIcon sx={{ fontSize: 14, mr: 0.4 }} />
                    Mark Read
                  </NeoButton>
                )}
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: "42vh", overflowY: "auto" }}>
                {(timeline?.messages ?? []).map((m) => (
                  <div
                    key={m.id}
                    style={{
                      border: `2px solid ${color.ink}`,
                      background: m.direction === "inbound" ? color.green : color.bg,
                      padding: 10,
                    }}
                  >
                    <div style={{ fontFamily: font.mono, fontSize: 10, fontWeight: 700, color: color.ink60 }}>
                      {m.direction.toUpperCase()} · {m.senderEmail} · {new Date(m.sentAt + "Z").toLocaleString()}
                    </div>
                    <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 13, marginTop: 3 }}>
                      {m.subject}
                    </div>
                    <pre style={{ margin: "6px 0 0", whiteSpace: "pre-wrap", fontFamily: font.body, fontSize: 12.5 }}>
                      {m.bodyText || ""}
                    </pre>
                  </div>
                ))}
              </div>

              {/* Reply Composer */}
              <div style={{ borderTop: `3px solid ${color.ink}`, paddingTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase" }}>
                    Reply from:
                  </span>
                  <select
                    value={replyAccountId}
                    onChange={(e) => setReplyAccountId(e.target.value)}
                    style={{ ...inputStyle, width: "auto", padding: "5px 8px" }}
                  >
                    {accounts.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {acc.label} ({acc.emailAddress})
                      </option>
                    ))}
                  </select>
                </div>
                <textarea
                  rows={4}
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                  placeholder="Write your reply..."
                  style={{ ...inputStyle, resize: "vertical" }}
                />
                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <NeoButton
                    size="sm"
                    disabled={!replyText.trim()}
                    loading={replyMut.isPending}
                    onClick={() => replyMut.mutate()}
                  >
                    <SendIcon sx={{ fontSize: 14, mr: 0.5 }} />
                    Send Reply
                  </NeoButton>
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
