import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import SaveIcon from "@mui/icons-material/Save";
import NotificationsActiveIcon from "@mui/icons-material/NotificationsActive";
import { marketingApi } from "../../api/marketing";
import { color, font, shadow, textColor } from "../../theme/neobrutalist";
import NeoButton from "../../components/neo/NeoButton";
import MessagingSettingsSection from "../../components/marketing/MessagingSettingsSection";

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

const KEY_GROUPS: {
  title: string;
  subtitle: string;
  bg: string;
  fields: { key: string; label: string; hint: string }[];
}[] = [
  {
    title: "1. Public Search X-Ray APIs",
    subtitle: "Finds public LinkedIn owner/founder snippets via Search APIs without touching LinkedIn directly.",
    bg: color.yellow,
    fields: [
      { key: "serperApiKey", label: "Serper.dev API Key", hint: "serper.dev (Google search JSON)" },
      { key: "braveSearchApiKey", label: "Brave Search API Key", hint: "api.search.brave.com" },
      { key: "serpapiApiKey", label: "SerpAPI Key", hint: "serpapi.com" },
    ],
  },
  {
    title: "2. Bulk Email Verifiers (Pattern Inference)",
    subtitle: "Cheaply tests generated patterns (first@, first.last@). Leave blank to use free built-in MX-only mode.",
    bg: color.green,
    fields: [
      { key: "millionverifierApiKey", label: "MillionVerifier API Key", hint: "millionverifier.com" },
      { key: "zerobounceApiKey", label: "ZeroBounce API Key", hint: "zerobounce.net" },
      { key: "neverbounceApiKey", label: "NeverBounce API Key", hint: "neverbounce.com" },
    ],
  },
  {
    title: "3. Official Business Registries",
    subtitle: "US NPPES, US Nonprofits (ProPublica), France RNE, Norway Brreg, Denmark CVR & GLEIF work FREE with no API key! Add optional free keys below for UK, NZ, AU, or higher OpenCorporates limits.",
    bg: color.blue,
    fields: [
      { key: "companiesHouseApiKey", label: "UK Companies House API Key", hint: "developer.company-information.service.gov.uk (free)" },
      { key: "nzbnApiKey", label: "New Zealand NZBN API Key (Optional)", hint: "api.business.govt.nz (free MBIE subscription key)" },
      { key: "abrGuid", label: "Australia ABR ABN Lookup GUID (Optional)", hint: "abr.business.gov.au/Tools/WebServices (free GUID)" },
      { key: "opencorporatesApiKey", label: "OpenCorporates API Key (Optional)", hint: "opencorporates.com" },
    ],
  },
];

export default function MarketingSettings() {
  const qc = useQueryClient();
  const [draftKeys, setDraftKeys] = useState<Record<string, string>>({});
  const [webhookUrl, setWebhookUrl] = useState("");
  const [alertOnReply, setAlertOnReply] = useState(true);
  const [alertOnAccountError, setAlertOnAccountError] = useState(true);
  const [alertOnBouncePause, setAlertOnBouncePause] = useState(true);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const { data: keysData } = useQuery({
    queryKey: ["marketing-enrichment-keys"],
    queryFn: marketingApi.getEnrichmentKeys,
  });

  const { data: alertsData } = useQuery({
    queryKey: ["marketing-settings"],
    queryFn: marketingApi.getSettings,
  });

  useEffect(() => {
    if (!alertsData) return;
    setWebhookUrl(alertsData.webhookUrl);
    setAlertOnReply(alertsData.alertOnReply);
    setAlertOnAccountError(alertsData.alertOnAccountError);
    setAlertOnBouncePause(alertsData.alertOnBouncePause);
  }, [alertsData]);

  const saveKeysMut = useMutation({
    mutationFn: () => {
      const payload: Record<string, string | null> = {};
      for (const [k, v] of Object.entries(draftKeys)) {
        if (v !== undefined) payload[k] = v;
      }
      return marketingApi.saveEnrichmentKeys(payload);
    },
    onSuccess: () => {
      setDraftKeys({});
      qc.invalidateQueries({ queryKey: ["marketing-enrichment-keys"] });
      setBanner({ kind: "ok", text: "Enrichment API keys saved." });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const saveAlertsMut = useMutation({
    mutationFn: () =>
      marketingApi.saveSettings({ webhookUrl, alertOnReply, alertOnAccountError, alertOnBouncePause }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-settings"] });
      setBanner({ kind: "ok", text: "Alert webhook settings saved." });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const testAlertMut = useMutation({
    mutationFn: marketingApi.testAlert,
    onSuccess: () => setBanner({ kind: "ok", text: "Test webhook alert delivered!" }),
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 22, maxWidth: 920 }}>
      <div>
        <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 32, color: color.ink }}>
          KEYS &amp; ALERTS
        </h1>
        <p style={{ margin: "6px 0 0", fontFamily: font.body, fontSize: 13.5, color: color.ink60, maxWidth: "65ch" }}>
          Third-party enrichment keys and workflow alert webhooks. For inbound access tokens, use{" "}
          <Link to="/api-keys" style={{ color: textColor.blue, fontWeight: 700 }}>API Keys</Link>; for global scraper &amp; AI keys, use{" "}
          <Link to="/settings" style={{ color: textColor.blue, fontWeight: 700 }}>App Settings</Link>.
        </p>
      </div>

      {banner && (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: banner.kind === "ok" ? color.green : color.pink,
            color: color.onAccent,
            padding: "10px 14px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 13.5,
          }}
        >
          <span>{banner.text}</span>
          <button type="button" aria-label="Dismiss notification" onClick={() => setBanner(null)} style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, color: color.onAccent, padding: 4, minWidth: 32, minHeight: 32, display: "grid", placeItems: "center" }}>
            ✕
          </button>
        </div>
      )}

      {/* Shared keys status (single pointer is in page subtitle — T13) */}
      <div style={{ border: `3px solid ${color.ink}`, background: color.sand, boxShadow: shadow.sm, padding: 14, display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
        <div style={{ fontFamily: font.body, fontSize: 12.5, color: color.ink }}>
          <strong>Global shared keys:</strong>{" "}
          Anthropic AI:{" "}
          <strong style={{ color: keysData?.sharedKeys.anthropicConfigured ? textColor.green : textColor.pink }}>
            {keysData?.sharedKeys.anthropicConfigured ? "✓ Configured" : "Not configured"}
          </strong>{" "}
          · Paid Waterfall:{" "}
          <strong>
            {keysData?.sharedKeys.waterfallProvidersConfigured.length
              ? keysData.sharedKeys.waterfallProvidersConfigured.join(", ")
              : "None"}
          </strong>
        </div>
      </div>

      {/* Collapsible provider key groups with per-group status summary (T13/T21) */}
      {KEY_GROUPS.map((grp, idx) => {
        const configuredCount = grp.fields.filter((f) => keysData?.keys[f.key]?.configured).length;
        const subColor = grp.bg === color.yellow || grp.bg === color.green ? color.onAccentMuted : color.onAccent;
        return (
        <details
          key={grp.title}
          open={idx === 0 || configuredCount > 0}
          style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm }}
        >
          <summary
            style={{
              background: grp.bg,
              color: color.onAccent,
              borderBottom: `3px solid ${color.ink}`,
              padding: "10px 16px",
              cursor: "pointer",
              listStyle: "none",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 12,
              flexWrap: "wrap",
            }}
          >
            <div>
              <div style={{ fontFamily: font.head, fontSize: 16 }}>{grp.title}</div>
              <div style={{ fontFamily: font.body, fontSize: 12, color: subColor, marginTop: 2, maxWidth: "65ch" }}>{grp.subtitle}</div>
            </div>
            <span
              style={{
                border: `2px solid ${color.ink}`,
                background: color.white,
                color: color.ink,
                padding: "2px 8px",
                fontFamily: font.mono,
                fontWeight: 700,
                fontSize: 11,
                whiteSpace: "nowrap",
              }}
            >
              {configuredCount} / {grp.fields.length} configured
            </span>
          </summary>
          <div style={{ padding: 16, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 14 }}>
            {grp.fields.map((f) => {
              const st = keysData?.keys[f.key];
              return (
                <div key={f.key}>
                  <label style={labelStyle}>
                    <span>{f.label}</span>
                    {st?.configured && (
                      <span style={{ fontFamily: font.mono, fontSize: 11, color: textColor.green }}>
                        SET ({st.masked})
                      </span>
                    )}
                  </label>
                  <input
                    type="password"
                    autoComplete="new-password"
                    name={`enrichment_key_${f.key}`}
                    value={draftKeys[f.key] ?? ""}
                    onChange={(e) => setDraftKeys({ ...draftKeys, [f.key]: e.target.value })}
                    placeholder={st?.configured ? "Enter new key to replace…" : f.hint}
                    style={inputStyle}
                  />
                </div>
              );
            })}
          </div>
        </details>
        );
      })}

      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <NeoButton
          loading={saveKeysMut.isPending}
          disabled={Object.keys(draftKeys).length === 0}
          onClick={() => saveKeysMut.mutate()}
        >
          <SaveIcon sx={{ fontSize: 16, mr: 0.5 }} />
          Save Enrichment Keys
        </NeoButton>
      </div>

      <MessagingSettingsSection />

      {/* Alert Webhook Settings */}
      <div style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, padding: 18, display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{ fontFamily: font.head, fontSize: 16, display: "flex", alignItems: "center", gap: 8 }}>
          <NotificationsActiveIcon sx={{ fontSize: 20 }} />
          AUTOMATION ALERT WEBHOOK
        </div>
        <input
          value={webhookUrl}
          onChange={(e) => setWebhookUrl(e.target.value)}
          placeholder="https://hooks.slack.com/services/... (Slack / Discord / Zapier)"
          style={inputStyle}
        />
        <div style={{ display: "flex", flexWrap: "wrap", gap: 16, fontFamily: font.body, fontSize: 12.5 }}>
          <label style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <input type="checkbox" checked={alertOnReply} onChange={(e) => setAlertOnReply(e.target.checked)} />
            Lead replied
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <input type="checkbox" checked={alertOnAccountError} onChange={(e) => setAlertOnAccountError(e.target.checked)} />
            Account send error
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <input type="checkbox" checked={alertOnBouncePause} onChange={(e) => setAlertOnBouncePause(e.target.checked)} />
            Bounce circuit breaker pause
          </label>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
          <NeoButton size="sm" variant="secondary" loading={testAlertMut.isPending} onClick={() => testAlertMut.mutate()}>
            Test Alert
          </NeoButton>
          <NeoButton size="sm" loading={saveAlertsMut.isPending} onClick={() => saveAlertsMut.mutate()}>
            Save Alerts
          </NeoButton>
        </div>
      </div>
    </div>
  );
}
