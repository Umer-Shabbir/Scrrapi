// Shared email template editor with cursor-aware {{token|fallback}} picker chips,
// Plain Text / HTML tabs, and live preview rendered against a real lead.

import { useRef, useState } from "react";
import DOMPurify from "dompurify";
import { useMutation, useQuery } from "@tanstack/react-query";
import VisibilityIcon from "@mui/icons-material/Visibility";
import CloseIcon from "@mui/icons-material/Close";
import { marketingApi } from "../../api/marketing";
import type { PreviewEmailResponse, SampleLead } from "../../types";
import { color, font, scrim, shadow } from "../../theme/neobrutalist";
import NeoButton from "../neo/NeoButton";

interface EmailTemplateFieldsProps {
  subject: string;
  bodyText: string;
  bodyHtml: string;
  onChange: (next: { subject?: string; bodyText?: string; bodyHtml?: string }) => void;
  accountId?: string;
  leadSetId?: string | null;
  sampleLeads?: SampleLead[];
  compact?: boolean;
}

const inputStyle: React.CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  border: `3px solid ${color.ink}`,
  background: color.white,
  padding: "8px 10px",
  fontFamily: font.body,
  fontSize: 13,
  color: color.ink,
  outline: "none",
};

const labelStyle: React.CSSProperties = {
  display: "block",
  fontFamily: font.body,
  fontWeight: 700,
  fontSize: 11,
  letterSpacing: "0.4px",
  textTransform: "uppercase",
  color: color.ink,
  marginBottom: 4,
};

export default function EmailTemplateFields({
  subject,
  bodyText,
  bodyHtml,
  onChange,
  accountId,
  leadSetId,
  sampleLeads = [],
  compact = false,
}: EmailTemplateFieldsProps) {
  const [bodyTab, setBodyTab] = useState<"text" | "html">("text");
  const [lastTarget, setLastTarget] = useState<"subject" | "bodyText" | "bodyHtml">("bodyText");
  const [selectedGroup, setSelectedGroup] = useState<string>("All");
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewLeadId, setPreviewLeadId] = useState<string>("");
  const [preview, setPreview] = useState<PreviewEmailResponse | null>(null);

  const subjectRef = useRef<HTMLInputElement | null>(null);
  const bodyTextRef = useRef<HTMLTextAreaElement | null>(null);
  const bodyHtmlRef = useRef<HTMLTextAreaElement | null>(null);

  const { data: tokensData } = useQuery({
    queryKey: ["marketing-tokens"],
    queryFn: marketingApi.getTokens,
    staleTime: 5 * 60_000,
  });

  const tokens = tokensData?.tokens ?? [];
  const groups = ["All", ...Array.from(new Set(tokens.map((t) => t.group)))];
  const visibleTokens =
    selectedGroup === "All" ? tokens : tokens.filter((t) => t.group === selectedGroup);

  const previewMutation = useMutation({
    mutationFn: (resultId?: string) =>
      marketingApi.previewTemplate({
        subject,
        bodyText,
        bodyHtml: bodyHtml.trim() || null,
        resultId: resultId || null,
        leadSetId: leadSetId || null,
        accountId: accountId || null,
      }),
    onSuccess: (res) => {
      setPreview(res);
      setPreviewOpen(true);
    },
  });

  const insertToken = (tokenKey: string) => {
    const snippet = `{{${tokenKey}}}`;
    const el =
      lastTarget === "subject"
        ? subjectRef.current
        : lastTarget === "bodyHtml"
          ? bodyHtmlRef.current
          : bodyTextRef.current;

    const currentValue =
      lastTarget === "subject" ? subject : lastTarget === "bodyHtml" ? bodyHtml : bodyText;

    if (el && typeof el.selectionStart === "number" && typeof el.selectionEnd === "number") {
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const updated = currentValue.slice(0, start) + snippet + currentValue.slice(end);
      onChange({ [lastTarget]: updated });
      requestAnimationFrame(() => {
        el.focus();
        el.setSelectionRange(start + snippet.length, start + snippet.length);
      });
    } else {
      onChange({ [lastTarget]: `${currentValue}${snippet}` });
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: compact ? 10 : 14 }}>
      <div>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 4 }}>
          <label style={{ ...labelStyle, marginBottom: 0 }}>Subject Line</label>
          <button
            type="button"
            onClick={() => previewMutation.mutate(previewLeadId || undefined)}
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 4,
              minHeight: 32,
              border: `2px solid ${color.ink}`,
              background: color.yellow,
              padding: "4px 10px",
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11,
              textTransform: "uppercase",
              cursor: "pointer",
              color: color.onAccent,
            }}
          >
            <VisibilityIcon sx={{ fontSize: 13 }} />
            Preview
          </button>
        </div>
        <input
          ref={subjectRef}
          type="text"
          value={subject}
          onFocus={() => setLastTarget("subject")}
          onChange={(e) => onChange({ subject: e.target.value })}
          placeholder="Quick question about {{name|your business}}"
          style={inputStyle}
        />
      </div>

      {/* Body Mode Switch */}
      <div>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 6 }}>
          <div style={{ display: "flex", gap: 4 }}>
            <button
              type="button"
              onClick={() => {
                setBodyTab("text");
                setLastTarget("bodyText");
              }}
              style={{
                minHeight: 32,
                border: `2px solid ${color.ink}`,
                background: bodyTab === "text" ? color.blue : color.white,
                color: bodyTab === "text" ? color.onAccent : color.ink,
                padding: "4px 10px",
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11,
                textTransform: "uppercase",
                cursor: "pointer",
              }}
            >
              Plain Text
            </button>
            <button
              type="button"
              onClick={() => {
                setBodyTab("html");
                setLastTarget("bodyHtml");
              }}
              style={{
                minHeight: 32,
                border: `2px solid ${color.ink}`,
                background: bodyTab === "html" ? color.purple : color.white,
                color: bodyTab === "html" ? color.onAccent : color.ink,
                padding: "4px 10px",
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11,
                textTransform: "uppercase",
                cursor: "pointer",
              }}
            >
              Optional HTML
            </button>
          </div>
          <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
            {"{{token|fallback}} · {Hi|Hey}"}
          </span>
        </div>

        {bodyTab === "text" ? (
          <textarea
            ref={bodyTextRef}
            value={bodyText}
            onFocus={() => setLastTarget("bodyText")}
            onChange={(e) => onChange({ bodyText: e.target.value })}
            rows={compact ? 7 : 10}
            placeholder={
              "Hi {{decision_maker_first_name|there}},\n\nI noticed {{name}} in {{city}}..."
            }
            style={{
              ...inputStyle,
              fontFamily: font.body,
              resize: "vertical",
              lineHeight: 1.45,
            }}
          />
        ) : (
          <textarea
            ref={bodyHtmlRef}
            value={bodyHtml}
            onFocus={() => setLastTarget("bodyHtml")}
            onChange={(e) => onChange({ bodyHtml: e.target.value })}
            rows={compact ? 7 : 10}
            placeholder={
              "<p>Hi {{decision_maker_first_name|there}},</p><p>I noticed <strong>{{name}}</strong> in {{city}}.</p>"
            }
            style={{
              ...inputStyle,
              fontFamily: font.mono,
              fontSize: 12,
              resize: "vertical",
              lineHeight: 1.45,
            }}
          />
        )}
      </div>

      {/* Token Picker */}
      <div
        style={{
          border: `2px solid ${color.ink}`,
          background: color.sand,
          padding: 8,
          display: "flex",
          flexDirection: "column",
          gap: 6,
        }}
      >
        <div style={{ display: "flex", flexWrap: "wrap", gap: 4, alignItems: "center" }}>
          <span
            style={{
              fontFamily: font.body,
              fontWeight: 700,
              fontSize: 11,
              textTransform: "uppercase",
              color: color.ink60,
              marginRight: 4,
            }}
          >
            Insert Token:
          </span>
          {groups.map((grp) => (
            <button
              key={grp}
              type="button"
              onClick={() => setSelectedGroup(grp)}
              style={{
                minHeight: 28,
                border: `1.5px solid ${color.ink}`,
                background: selectedGroup === grp ? color.ink : color.white,
                color: selectedGroup === grp ? color.white : color.ink,
                padding: "2px 8px",
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 11,
                textTransform: "uppercase",
                cursor: "pointer",
              }}
            >
              {grp}
            </button>
          ))}
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 4, maxHeight: 112, overflowY: "auto" }}>
          {visibleTokens.map((tok) => (
            <button
              key={tok.token}
              type="button"
              title={`${tok.label} — e.g. ${tok.example}`}
              onClick={() => insertToken(tok.token)}
              style={{
                minHeight: 28,
                border: `2px solid ${color.ink}`,
                background: color.white,
                color: color.ink,
                padding: "3px 8px",
                fontFamily: font.mono,
                fontSize: 11,
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              {`{{${tok.token}}}`}
            </button>
          ))}
        </div>
      </div>

      {/* Live Preview Modal */}
      {previewOpen && (
        <div
          onClick={() => setPreviewOpen(false)}
          style={{
            position: "fixed",
            inset: 0,
            background: scrim,
            zIndex: 1400,
            display: "grid",
            placeItems: "center",
            padding: 16,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "min(680px, 100%)",
              maxHeight: "88vh",
              overflowY: "auto",
              background: color.bg,
              border: `3px solid ${color.ink}`,
              boxShadow: shadow.md,
              padding: 20,
              display: "flex",
              flexDirection: "column",
              gap: 12,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink }}>
                LIVE EMAIL PREVIEW
              </h3>
              <button
                type="button"
                onClick={() => setPreviewOpen(false)}
                style={{
                  border: `2px solid ${color.ink}`,
                  background: color.white,
                  width: 30,
                  height: 30,
                  display: "grid",
                  placeItems: "center",
                  cursor: "pointer",
                }}
              >
                <CloseIcon sx={{ fontSize: 16 }} />
              </button>
            </div>

            {sampleLeads.length > 0 && (
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <label style={{ ...labelStyle, marginBottom: 0, whiteSpace: "nowrap" }}>
                  Sample Lead:
                </label>
                <select
                  value={previewLeadId}
                  onChange={(e) => {
                    setPreviewLeadId(e.target.value);
                    previewMutation.mutate(e.target.value || undefined);
                  }}
                  style={{ ...inputStyle, flex: 1, padding: "6px 8px" }}
                >
                  <option value="">First lead with email</option>
                  {sampleLeads.map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.name || "Unnamed"} {l.email ? `(${l.email})` : "(no email)"}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {preview && (
              <div
                style={{
                  border: `3px solid ${color.ink}`,
                  background: color.white,
                  padding: 16,
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div style={{ borderBottom: `2px solid ${color.rule}`, paddingBottom: 8, fontFamily: font.body, fontSize: 12, color: color.ink60 }}>
                  <div>
                    <strong>To:</strong> {preview.lead.name || "Sample Lead"}{" "}
                    {preview.lead.email ? `<${preview.lead.email}>` : ""}
                  </div>
                  <div style={{ marginTop: 4, color: color.ink, fontSize: 14 }}>
                    <strong>Subject:</strong> {preview.subject || "(empty)"}
                  </div>
                </div>
                {preview.bodyHtml ? (
                  <div
                    style={{ fontFamily: font.body, fontSize: 13, color: color.ink, lineHeight: 1.5 }}
                    dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(preview.bodyHtml) }}
                  />
                ) : (
                  <pre
                    style={{
                      margin: 0,
                      whiteSpace: "pre-wrap",
                      fontFamily: font.body,
                      fontSize: 13,
                      color: color.ink,
                      lineHeight: 1.5,
                    }}
                  >
                    {preview.bodyText || "(empty)"}
                  </pre>
                )}
              </div>
            )}

            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <NeoButton variant="secondary" size="sm" onClick={() => setPreviewOpen(false)}>
                Close
              </NeoButton>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
