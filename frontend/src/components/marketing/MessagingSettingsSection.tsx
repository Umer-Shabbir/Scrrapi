// Messaging, Social DM & Sheets/Airtable credentials section embedded in MarketingSettings.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import SaveIcon from "@mui/icons-material/Save";
import { marketingApi } from "../../api/marketing";
import { color, font, shadow, textColor } from "../../theme/neobrutalist";
import NeoButton from "../neo/NeoButton";

const inputStyle: React.CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  border: `3px solid ${color.ink}`,
  background: color.white,
  padding: "8px 10px",
  fontFamily: font.mono,
  fontSize: 12.5,
  color: color.ink,
};

const labelStyle: React.CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  fontFamily: font.body,
  fontWeight: 700,
  fontSize: 11,
  textTransform: "uppercase",
  letterSpacing: "0.4px",
  color: color.ink,
  marginBottom: 4,
};

const GROUPS: {
  title: string;
  subtitle: string;
  bg: string;
  fields: { key: string; label: string; hint: string; isSecret: boolean; multiline?: boolean }[];
}[] = [
  {
    title: "4. WhatsApp Messaging (Meta Cloud & Twilio)",
    subtitle:
      "Used by Send WhatsApp nodes. Inbound webhooks: GET/POST /api/marketing/webhooks/whatsapp/meta and POST /api/marketing/webhooks/whatsapp/twilio.",
    bg: "#4ade80",
    fields: [
      { key: "metaWhatsappAccessToken", label: "Meta Access Token", hint: "Permanent Cloud API token", isSecret: true },
      { key: "metaWhatsappPhoneNumberId", label: "Meta Phone Number ID", hint: "e.g. 123456789012345", isSecret: false },
      { key: "metaWhatsappVerifyToken", label: "Meta Webhook Verify Token", hint: "Match Meta Dashboard verify token", isSecret: true },
      { key: "metaWhatsappAppSecret", label: "Meta App Secret (optional)", hint: "Verifies X-Hub-Signature-256", isSecret: true },
      { key: "twilioAccountSid", label: "Twilio Account SID", hint: "ACxxxxxxxxxxxxxxxx", isSecret: false },
      { key: "twilioAuthToken", label: "Twilio Auth Token", hint: "Twilio Auth Token", isSecret: true },
      { key: "twilioWhatsappFrom", label: "Twilio WhatsApp From", hint: "whatsapp:+14155238886", isSecret: false },
    ],
  },
  {
    title: "5. Social DM APIs (Unipile / HeyReach)",
    subtitle:
      "Optional for Social DM / Task nodes. Leave blank to always route outreach to the manual Follow-Up Tasks queue.",
    bg: "#c4b5fd",
    fields: [
      { key: "unipileApiKey", label: "Unipile API Key", hint: "Unipile X-API-KEY", isSecret: true },
      { key: "unipileDsn", label: "Unipile DSN / Base URL", hint: "apiX.unipile.com:PORT", isSecret: false },
      { key: "unipileAccountId", label: "Unipile Account ID", hint: "Connected LI/IG/FB account id", isSecret: false },
      { key: "heyreachApiKey", label: "HeyReach API Key", hint: "HeyReach X-API-KEY", isSecret: true },
      { key: "heyreachCampaignId", label: "Default HeyReach Campaign ID", hint: "Numeric campaign ID", isSecret: false },
    ],
  },
  {
    title: "6. Google Sheets & Airtable",
    subtitle:
      "Used by Sheets / Airtable Append Row nodes. Google Sheets accepts either this JSON or GOOGLE_SHEETS_CREDENTIALS_PATH in .env.",
    bg: "#6ee7b7",
    fields: [
      { key: "airtableApiKey", label: "Airtable Personal Access Token", hint: "patXXXXXXXX...", isSecret: true },
      {
        key: "googleSheetsCredentialsJson",
        label: "Google Service Account JSON (optional)",
        hint: '{"type":"service_account",...}',
        isSecret: true,
        multiline: true,
      },
    ],
  },
];

export default function MessagingSettingsSection() {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const { data } = useQuery({
    queryKey: ["marketing-messaging-keys"],
    queryFn: marketingApi.getMessagingKeys,
  });

  const saveMut = useMutation({
    mutationFn: () => marketingApi.saveMessagingKeys(draft),
    onSuccess: () => {
      setDraft({});
      setMsg({ kind: "ok", text: "Messaging, Social DM & Sheets credentials saved." });
      qc.invalidateQueries({ queryKey: ["marketing-messaging-keys"] });
    },
    onError: (err: Error) => setMsg({ kind: "err", text: err.message }),
  });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {msg && (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: msg.kind === "ok" ? color.green : color.pink,
            color: color.onAccent,
            padding: "8px 12px",
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 12.5,
            display: "flex",
            justifyContent: "space-between",
          }}
        >
          <span>{msg.text}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setMsg(null)}
            style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, color: color.onAccent, minWidth: 28, minHeight: 28, display: "grid", placeItems: "center" }}
          >
            ✕
          </button>
        </div>
      )}

      {data && (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: color.sand,
            padding: "10px 14px",
            fontFamily: font.mono,
            fontSize: 11.5,
            display: "flex",
            flexWrap: "wrap",
            gap: 14,
          }}
        >
          <span>Meta WA: {data.ready.metaWhatsapp ? "✓" : "—"}</span>
          <span>Twilio WA: {data.ready.twilioWhatsapp ? "✓" : "—"}</span>
          <span>Unipile: {data.ready.unipile ? "✓" : "—"}</span>
          <span>HeyReach: {data.ready.heyreach ? "✓" : "—"}</span>
          <span>Airtable: {data.ready.airtable ? "✓" : "—"}</span>
          <span>
            Google Sheets: {data.ready.googleSheets ? "✓" : "—"}
            {data.googleSheetsEnvPathConfigured ? " (env path)" : ""}
          </span>
        </div>
      )}

      {GROUPS.map((grp) => (
        <div key={grp.title} style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm }}>
          <div style={{ background: grp.bg, color: color.onAccent, borderBottom: `3px solid ${color.ink}`, padding: "10px 16px" }}>
            <div style={{ fontFamily: font.head, fontSize: 16 }}>{grp.title}</div>
            <div style={{ fontFamily: font.body, fontSize: 12, opacity: 0.9, marginTop: 2 }}>{grp.subtitle}</div>
          </div>
          <div style={{ padding: 16, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 14 }}>
            {grp.fields.map((f) => {
              const st = data?.keys[f.key];
              const currVal =
                f.key in draft ? draft[f.key] : !f.isSecret && st?.value ? st.value : "";
              return (
                <div key={f.key} style={f.multiline ? { gridColumn: "1 / -1" } : undefined}>
                  <label style={labelStyle}>
                    <span>{f.label}</span>
                    <span style={{ fontFamily: font.mono, fontSize: 11, color: st?.configured ? textColor.green : color.ink60 }}>
                      {st?.configured ? `SET (${f.isSecret ? st.masked : "saved"})` : "NOT SET"}
                    </span>
                  </label>
                  {f.multiline ? (
                    <textarea
                      rows={3}
                      value={currVal}
                      onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
                      placeholder={st?.configured ? "Paste new JSON to replace…" : f.hint}
                      style={{ ...inputStyle, resize: "vertical" }}
                    />
                  ) : (
                    <input
                      type={f.isSecret ? "password" : "text"}
                      autoComplete="new-password"
                      value={currVal}
                      onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
                      placeholder={st?.configured && f.isSecret ? "Enter new value to replace…" : f.hint}
                      style={inputStyle}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}

      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <NeoButton
          loading={saveMut.isPending}
          disabled={Object.keys(draft).length === 0}
          onClick={() => saveMut.mutate()}
        >
          <SaveIcon sx={{ fontSize: 16, mr: 0.5 }} />
          Save Messaging &amp; Sheets Keys
        </NeoButton>
      </div>
    </div>
  );
}
