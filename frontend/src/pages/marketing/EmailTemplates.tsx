import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import AddIcon from "@mui/icons-material/Add";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import SaveIcon from "@mui/icons-material/Save";
import { marketingApi } from "../../api/marketing";
import type { EmailTemplate } from "../../types";
import { color, font, shadow } from "../../theme/neobrutalist";
import EmailTemplateFields from "../../components/marketing/EmailTemplateFields";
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

export default function EmailTemplates() {
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [subject, setSubject] = useState("");
  const [bodyText, setBodyText] = useState("");
  const [bodyHtml, setBodyHtml] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["marketing-templates"],
    queryFn: marketingApi.listTemplates,
  });

  const templates = useMemo(() => data?.items ?? [], [data]);
  const filtered = templates.filter(
    (t) =>
      t.name.toLowerCase().includes(search.toLowerCase()) ||
      t.subject.toLowerCase().includes(search.toLowerCase()),
  );

  const selected: EmailTemplate | null =
    templates.find((t) => t.id === selectedId) ?? null;

  useEffect(() => {
    if (!selectedId && templates.length > 0) {
      loadIntoForm(templates[0]);
    }
  }, [templates, selectedId]);

  const loadIntoForm = (t: EmailTemplate) => {
    setSelectedId(t.id);
    setName(t.name);
    setDescription(t.description ?? "");
    setSubject(t.subject);
    setBodyText(t.bodyText);
    setBodyHtml(t.bodyHtml ?? "");
    setNotice(null);
  };

  const startNew = () => {
    setSelectedId("__new__");
    setName("New Outreach Template");
    setDescription("");
    setSubject("Quick question about {{name|your business}}");
    setBodyText(
      "Hi {{decision_maker_first_name|there}},\n\nI came across {{name}} in {{city}} and noticed {{ai_icebreaker|your strong local reputation}}.\n\nWould you be open to a quick 5-minute chat this week?\n\nBest,\n{{sender_name}}",
    );
    setBodyHtml("");
    setNotice(null);
  };

  const saveMutation = useMutation({
    mutationFn: () => {
      const payload = {
        name: name.trim() || "Untitled Template",
        description: description.trim() || undefined,
        subject,
        bodyText,
        bodyHtml: bodyHtml.trim() || null,
      };
      if (!selectedId || selectedId === "__new__") {
        return marketingApi.createTemplate(payload);
      }
      return marketingApi.updateTemplate(selectedId, payload);
    },
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ["marketing-templates"] });
      setSelectedId(saved.id);
      setNotice("Saved template.");
    },
  });

  const dupMutation = useMutation({
    mutationFn: (id: string) => marketingApi.duplicateTemplate(id),
    onSuccess: (copy) => {
      qc.invalidateQueries({ queryKey: ["marketing-templates"] });
      loadIntoForm(copy);
      setNotice("Duplicated template.");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => marketingApi.deleteTemplate(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-templates"] });
      setSelectedId(null);
      setName("");
      setSubject("");
      setBodyText("");
      setBodyHtml("");
      setNotice("Deleted template.");
    },
  });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "flex-end", gap: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 32, color: color.ink }}>
            EMAIL TEMPLATES
          </h1>
          <p style={{ margin: "6px 0 0", fontFamily: font.body, fontSize: 13.5, color: color.ink60, maxWidth: "65ch" }}>
            Reusable outreach email bodies with personalization tokens for Gmail and SMTP nodes (separate from Job Templates).
          </p>
        </div>
        <NeoButton onClick={startNew}>
          <AddIcon sx={{ fontSize: 18, mr: 0.5 }} />
          New Email Template
        </NeoButton>
      </div>

      <div className="neo-responsive-row" style={{ display: "flex", gap: 18, alignItems: "flex-start" }}>
        {/* Left Template List */}
        <div
          className="neo-responsive-fill"
          style={{
            width: 300,
            flexShrink: 0,
            border: `3px solid ${color.ink}`,
            background: color.white,
            boxShadow: shadow.sm,
            padding: 12,
            display: "flex",
            flexDirection: "column",
            gap: 10,
          }}
        >
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search templates..."
            aria-label="Search email templates"
            style={{ ...inputStyle, padding: "6px 10px" }}
          />
          {isLoading ? (
            <>
              <SkeletonCard height={54} />
              <SkeletonCard height={54} />
            </>
          ) : filtered.length === 0 ? (
            <div style={{ padding: 16, textAlign: "center", fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
              No templates yet. Click <strong>New Template</strong> to build one.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: "65vh", overflowY: "auto" }}>
              {filtered.map((t) => {
                const active = selectedId === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => loadIntoForm(t)}
                    style={{
                      border: `2px solid ${color.ink}`,
                      background: active ? color.yellow : color.bg,
                      padding: "8px 10px",
                      textAlign: "left",
                      cursor: "pointer",
                    }}
                  >
                    <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 13.5, color: active ? color.onAccent : color.ink }}>
                      {t.name}
                    </div>
                    <div
                      style={{
                        fontFamily: font.mono,
                        fontSize: 11,
                        color: active ? color.onAccentMuted : color.ink60,
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        marginTop: 2,
                      }}
                    >
                      {t.subject || "(no subject)"}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Right Template Editor */}
        <div
          style={{
            flex: 1,
            minWidth: 0,
            border: `3px solid ${color.ink}`,
            background: color.white,
            boxShadow: shadow.sm,
            padding: 20,
            display: "flex",
            flexDirection: "column",
            gap: 14,
          }}
        >
          {!selectedId ? (
            <div style={{ padding: 40, textAlign: "center", fontFamily: font.body, fontSize: 13.5, color: color.ink60, display: "flex", flexDirection: "column", alignItems: "center", gap: 12 }}>
              <span>
                {templates.length === 0
                  ? "No email templates created yet. Create your first outreach template to get started."
                  : "Select a template on the left or create a new one."}
              </span>
              {templates.length === 0 && (
                <NeoButton size="sm" onClick={startNew}>
                  <AddIcon sx={{ fontSize: 16, mr: 0.4 }} />
                  Create Template
                </NeoButton>
              )}
            </div>
          ) : (
            <>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
                <div>
                  <label style={{ display: "block", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", marginBottom: 4 }}>
                    Template Name
                  </label>
                  <input value={name} onChange={(e) => setName(e.target.value)} style={inputStyle} />
                </div>
                <div>
                  <label style={{ display: "block", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", marginBottom: 4 }}>
                    Description (Optional)
                  </label>
                  <input
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    placeholder="Cold intro for local services"
                    style={inputStyle}
                  />
                </div>
              </div>

              <EmailTemplateFields
                subject={subject}
                bodyText={bodyText}
                bodyHtml={bodyHtml}
                onChange={(next) => {
                  if (next.subject !== undefined) setSubject(next.subject);
                  if (next.bodyText !== undefined) setBodyText(next.bodyText);
                  if (next.bodyHtml !== undefined) setBodyHtml(next.bodyHtml);
                }}
              />

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                <div style={{ fontFamily: font.body, fontSize: 12.5, fontWeight: 700, color: color.ink60 }}>
                  {notice ?? ""}
                </div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", width: "100%", justifyContent: "flex-end" }}>
                  {selected && (
                    <>
                      <NeoButton
                        size="sm"
                        variant="secondary"
                        onClick={() => dupMutation.mutate(selected.id)}
                      >
                        <ContentCopyIcon sx={{ fontSize: 15, mr: 0.5 }} />
                        Duplicate
                      </NeoButton>
                      <NeoButton
                        size="sm"
                        variant="destructive"
                        onClick={() => {
                          if (confirm(`Delete template "${selected.name}"?`)) {
                            deleteMutation.mutate(selected.id);
                          }
                        }}
                      >
                        <DeleteOutlineIcon sx={{ fontSize: 15, mr: 0.5 }} />
                        Delete
                      </NeoButton>
                    </>
                  )}
                  <NeoButton size="sm" loading={saveMutation.isPending} onClick={() => saveMutation.mutate()}>
                    <SaveIcon sx={{ fontSize: 15, mr: 0.5 }} />
                    Save Template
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
