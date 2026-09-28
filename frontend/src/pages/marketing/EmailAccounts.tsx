import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import AddIcon from "@mui/icons-material/Add";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import EditIcon from "@mui/icons-material/Edit";
import EmailIcon from "@mui/icons-material/Email";
import GoogleIcon from "@mui/icons-material/Google";
import SendIcon from "@mui/icons-material/Send";
import SyncIcon from "@mui/icons-material/Sync";
import CloseIcon from "@mui/icons-material/Close";
import { marketingApi, type SmtpAccountPayload } from "../../api/marketing";
import type { EmailAccount } from "../../types";
import { color, font, scrim, shadow } from "../../theme/neobrutalist";
import InlineWarning from "../../components/neo/InlineWarning";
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

const PROVIDER_META: Record<string, { label: string; bg: string }> = {
  gmail_oauth: { label: "Gmail OAuth", bg: color.yellow },
  gmail_smtp: { label: "Gmail App PW", bg: color.orange },
  smtp_imap: { label: "SMTP / IMAP", bg: color.blue },
};

const EMPTY_FORM: SmtpAccountPayload = {
  label: "",
  provider: "smtp_imap",
  emailAddress: "",
  senderName: "",
  signatureText: "",
  dailySendLimit: 50,
  minSendIntervalS: 60,
  warmupEnabled: false,
  warmupStartLimit: 10,
  warmupDailyIncrement: 5,
  bouncePauseThresholdPct: 5,
  smtpHost: "",
  smtpPort: 587,
  smtpSecurity: "starttls",
  smtpUsername: "",
  smtpPassword: "",
  imapHost: "",
  imapPort: 993,
  imapSecurity: "ssl",
  imapUsername: "",
  imapPassword: "",
  verifyOnSave: true,
};

export default function EmailAccounts() {
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [tab, setTab] = useState<"google" | "gmail_smtp" | "smtp_imap">("google");
  const [googleLabel, setGoogleLabel] = useState("");
  const [editing, setEditing] = useState<EmailAccount | null>(null);
  const [form, setForm] = useState<SmtpAccountPayload>(EMPTY_FORM);
  const [sameImapCreds, setSameImapCreds] = useState(true);
  const [testSendTarget, setTestSendTarget] = useState<EmailAccount | null>(null);
  const [testSendTo, setTestSendTo] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    const connected = searchParams.get("connected");
    const err = searchParams.get("error");
    if (connected) {
      setBanner({ kind: "ok", text: `Connected Gmail account ${connected}` });
      setSearchParams({}, { replace: true });
      qc.invalidateQueries({ queryKey: ["marketing-accounts"] });
    } else if (err) {
      setBanner({ kind: "err", text: `Google sign-in failed: ${err}` });
      setSearchParams({}, { replace: true });
    }
  }, [searchParams, setSearchParams, qc]);

  const { data: config } = useQuery({
    queryKey: ["marketing-config"],
    queryFn: marketingApi.getConfig,
  });

  const { data, isLoading } = useQuery({
    queryKey: ["marketing-accounts"],
    queryFn: marketingApi.listAccounts,
  });

  const accounts = data?.items ?? [];

  const openCreate = (initialTab: "google" | "gmail_smtp" | "smtp_imap" = "google") => {
    setEditing(null);
    setFormError(null);
    setTab(initialTab);
    setSameImapCreds(true);
    setForm({
      ...EMPTY_FORM,
      provider: initialTab === "gmail_smtp" ? "gmail_smtp" : "smtp_imap",
      smtpHost: initialTab === "gmail_smtp" ? "smtp.gmail.com" : "",
      smtpPort: initialTab === "gmail_smtp" ? 465 : 587,
      smtpSecurity: initialTab === "gmail_smtp" ? "ssl" : "starttls",
      imapHost: initialTab === "gmail_smtp" ? "imap.gmail.com" : "",
      imapPort: 993,
      imapSecurity: "ssl",
    });
    setModalOpen(true);
  };

  const openEdit = (acc: EmailAccount) => {
    setEditing(acc);
    setFormError(null);
    setTab(acc.provider === "gmail_smtp" ? "gmail_smtp" : "smtp_imap");
    setForm({
      label: acc.label,
      provider: acc.provider === "gmail_smtp" ? "gmail_smtp" : "smtp_imap",
      emailAddress: acc.emailAddress,
      senderName: acc.senderName ?? "",
      signatureText: acc.signatureText ?? "",
      dailySendLimit: acc.dailySendLimit,
      minSendIntervalS: acc.minSendIntervalS,
      warmupEnabled: acc.warmupEnabled,
      warmupStartLimit: acc.warmupStartLimit,
      warmupDailyIncrement: acc.warmupDailyIncrement,
      bouncePauseThresholdPct: acc.bouncePauseThresholdPct,
      smtpHost: acc.smtpHost ?? "",
      smtpPort: acc.smtpPort ?? 587,
      smtpSecurity: (acc.smtpSecurity as "ssl" | "starttls" | "none") ?? "starttls",
      smtpUsername: acc.smtpUsername ?? "",
      smtpPassword: "",
      imapHost: acc.imapHost ?? "",
      imapPort: acc.imapPort ?? 993,
      imapSecurity: (acc.imapSecurity as "ssl" | "starttls" | "none") ?? "ssl",
      imapUsername: acc.imapUsername ?? "",
      imapPassword: "",
      verifyOnSave: false,
    });
    setModalOpen(true);
  };

  const googleAuthMutation = useMutation({
    mutationFn: () => marketingApi.getGmailAuthUrl(googleLabel || undefined),
    onSuccess: (res) => {
      window.location.href = res.url;
    },
    onError: (err: Error) => setFormError(err.message),
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (editing) {
        const patch: Record<string, unknown> = {
          label: form.label,
          senderName: form.senderName,
          signatureText: form.signatureText,
          dailySendLimit: form.dailySendLimit,
          minSendIntervalS: form.minSendIntervalS,
          warmupEnabled: form.warmupEnabled,
          warmupStartLimit: Number(form.warmupStartLimit ?? 10),
          warmupDailyIncrement: Number(form.warmupDailyIncrement ?? 5),
          bouncePauseThresholdPct: Number(form.bouncePauseThresholdPct ?? 5),
        };
        if (editing.provider !== "gmail_oauth") {
          patch.smtpHost = form.smtpHost;
          patch.smtpPort = Number(form.smtpPort);
          patch.smtpSecurity = form.smtpSecurity;
          patch.smtpUsername = form.smtpUsername;
          patch.imapHost = form.imapHost;
          patch.imapPort = Number(form.imapPort);
          patch.imapSecurity = form.imapSecurity;
          patch.imapUsername = sameImapCreds ? form.smtpUsername : form.imapUsername;
          if (form.smtpPassword) patch.smtpPassword = form.smtpPassword;
          if (form.imapPassword) patch.imapPassword = form.imapPassword;
        }
        return marketingApi.updateAccount(editing.id, patch);
      }
      const payload: SmtpAccountPayload = {
        ...form,
        provider: tab === "gmail_smtp" ? "gmail_smtp" : "smtp_imap",
        smtpPort: Number(form.smtpPort),
        imapPort: Number(form.imapPort),
        imapUsername: sameImapCreds ? form.smtpUsername || form.emailAddress : form.imapUsername,
        imapPassword: sameImapCreds ? form.smtpPassword : form.imapPassword || form.smtpPassword,
      };
      return marketingApi.createSmtpAccount(payload);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-accounts"] });
      setModalOpen(false);
      setBanner({ kind: "ok", text: editing ? "Email account updated." : "Email account connected and verified." });
    },
    onError: (err: Error) => setFormError(err.message),
  });

  const testMutation = useMutation({
    mutationFn: (id: string) => marketingApi.testAccount(id),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["marketing-accounts"] });
      const summary = Object.entries(res.checks)
        .map(([k, v]) => `${k.toUpperCase()}: ${v}`)
        .join(" · ");
      setBanner({ kind: "ok", text: `Connection OK (${summary})` });
    },
    onError: (err: Error) => {
      qc.invalidateQueries({ queryKey: ["marketing-accounts"] });
      setBanner({ kind: "err", text: err.message });
    },
  });

  const testSendMutation = useMutation({
    mutationFn: () => marketingApi.testSendAccount(testSendTarget!.id, { to: testSendTo }),
    onSuccess: () => {
      setBanner({ kind: "ok", text: `Test email sent to ${testSendTo}` });
      setTestSendTarget(null);
      setTestSendTo("");
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => marketingApi.deleteAccount(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-accounts"] });
      setBanner({ kind: "ok", text: "Email account removed." });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "flex-end", gap: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 32, color: color.ink }}>
            EMAIL ACCOUNTS
          </h1>
          <p style={{ margin: "6px 0 0", fontFamily: font.body, fontSize: 13.5, color: color.ink60, maxWidth: "65ch" }}>
            Connect Gmail (Sign in with Google or App Password) or professional SMTP/IMAP mailboxes for automation nodes.
          </p>
        </div>
        <NeoButton onClick={() => openCreate("google")}>
          <AddIcon sx={{ fontSize: 18, mr: 0.5 }} />
          Connect Account
        </NeoButton>
      </div>

      {banner && (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: banner.kind === "ok" ? color.green : color.pink,
            padding: "10px 14px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            fontFamily: font.body,
            fontWeight: 700,
            fontSize: 13,
            color: color.ink,
          }}
        >
          <span>{banner.text}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setBanner(null)}
            style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, color: color.ink, padding: 4 }}
          >
            ✕
          </button>
        </div>
      )}

      {isLoading ? (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(320px, 1fr))", gap: 16 }}>
          <SkeletonCard height={180} />
          <SkeletonCard height={180} />
        </div>
      ) : accounts.length === 0 ? (
        <div
          style={{
            border: `3px solid ${color.ink}`,
            background: color.white,
            boxShadow: shadow.sm,
            padding: 40,
            textAlign: "center",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 12,
          }}
        >
          <EmailIcon sx={{ fontSize: 40, color: color.ink }} />
          <div style={{ fontFamily: font.head, fontSize: 20, color: color.ink }}>No email accounts connected yet</div>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 13.5, color: color.ink60, maxWidth: 460 }}>
            Add a Gmail account using Google Sign-In or an App Password, or configure your business domain SMTP/IMAP credentials.
          </p>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", justifyContent: "center", marginTop: 6 }}>
            <NeoButton size="sm" onClick={() => openCreate("google")}>
              Sign in with Google
            </NeoButton>
            <NeoButton size="sm" variant="secondary" onClick={() => openCreate("gmail_smtp")}>
              Gmail App Password
            </NeoButton>
            <NeoButton size="sm" variant="secondary" onClick={() => openCreate("smtp_imap")}>
              Custom SMTP / IMAP
            </NeoButton>
          </div>
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(340px, 1fr))", gap: 18 }}>
          {accounts.map((acc) => {
            const pmeta = PROVIDER_META[acc.provider] ?? { label: acc.provider, bg: color.sand };
            const cap = acc.effectiveDailyLimit || acc.dailySendLimit;
            const pct = cap > 0 ? Math.min(100, Math.round((acc.sentTodayCount / cap) * 100)) : 0;
            return (
              <div
                key={acc.id}
                style={{
                  border: `3px solid ${color.ink}`,
                  background: color.white,
                  boxShadow: shadow.sm,
                  padding: 18,
                  display: "flex",
                  flexDirection: "column",
                  gap: 12,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 6 }}>
                      <span
                        style={{
                          border: `2px solid ${color.ink}`,
                          background: pmeta.bg,
                          padding: "1px 7px",
                          fontFamily: font.body,
                          fontWeight: 700,
                          fontSize: 10,
                          textTransform: "uppercase",
                          color: color.ink,
                        }}
                      >
                        {pmeta.label}
                      </span>
                      <span
                        style={{
                          border: `2px solid ${color.ink}`,
                          background:
                            acc.status === "connected"
                              ? color.green
                              : acc.status === "error"
                                ? color.pink
                                : color.sand,
                          padding: "1px 7px",
                          fontFamily: font.body,
                          fontWeight: 700,
                          fontSize: 10,
                          textTransform: "uppercase",
                          color: color.ink,
                        }}
                      >
                        {acc.status === "connected" ? "✓ CONNECTED" : acc.status}
                      </span>
                    </div>
                    <div style={{ fontFamily: font.head, fontSize: 17, color: color.ink, overflow: "hidden", textOverflow: "ellipsis" }}>
                      {acc.label}
                    </div>
                    <div style={{ fontFamily: font.mono, fontSize: 12, color: color.ink60 }}>
                      {acc.senderName ? `${acc.senderName} <${acc.emailAddress}>` : acc.emailAddress}
                    </div>
                  </div>
                </div>

                {/* Daily send meter */}
                <div style={{ border: `2px solid ${color.ink}`, background: color.sand, padding: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink, marginBottom: 4 }}>
                    <span>SENT TODAY</span>
                    <span>
                      {acc.sentTodayCount} / {cap}
                      {acc.warmupEnabled && cap < acc.dailySendLimit ? ` (ramp→${acc.dailySendLimit})` : ""}
                    </span>
                  </div>
                  <div style={{ height: 8, background: color.white, border: `2px solid ${color.ink}` }}>
                    <div style={{ height: "100%", width: `${pct}%`, background: pct >= 90 ? color.pink : color.green }} />
                  </div>
                  <div style={{ marginTop: 4, fontFamily: font.mono, fontSize: 10.5, color: color.ink60 }}>
                    Min interval: {acc.minSendIntervalS}s
                    {acc.warmupEnabled ? " · Warmup ON" : ""}
                    {acc.bouncePauseThresholdPct > 0 ? ` · Breaker ${acc.bouncePauseThresholdPct}%` : ""}
                    {acc.imapHost ? ` · IMAP: ${acc.imapHost}` : ""}
                  </div>
                </div>

                {acc.pausedReason && (
                  <InlineWarning>
                    <span style={{ fontSize: 11.5 }}>{acc.pausedReason}</span>
                  </InlineWarning>
                )}

                {acc.lastError && (
                  <InlineWarning>
                    <span style={{ fontSize: 11.5 }}>{acc.lastError}</span>
                  </InlineWarning>
                )}

                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: "auto" }}>
                  <NeoButton
                    size="sm"
                    variant="secondary"
                    aria-label={`Test connection for ${acc.label}`}
                    title="Verify SMTP/IMAP/OAuth login credentials"
                    loading={testMutation.isPending && testMutation.variables === acc.id}
                    onClick={() => testMutation.mutate(acc.id)}
                  >
                    <SyncIcon sx={{ fontSize: 14, mr: 0.5 }} />
                    Test Login
                  </NeoButton>
                  <NeoButton
                    size="sm"
                    variant="secondary"
                    aria-label={`Send test email from ${acc.label}`}
                    title="Send a real test email message from this account"
                    onClick={() => {
                      setTestSendTarget(acc);
                      setTestSendTo(acc.emailAddress);
                    }}
                  >
                    <SendIcon sx={{ fontSize: 14, mr: 0.5 }} />
                    Send Test Email
                  </NeoButton>
                  <NeoButton
                    size="sm"
                    variant="secondary"
                    aria-label={`Edit ${acc.label}`}
                    title={`Edit ${acc.label}`}
                    onClick={() => openEdit(acc)}
                  >
                    <EditIcon sx={{ fontSize: 14 }} />
                  </NeoButton>
                  <NeoButton
                    size="sm"
                    variant="destructive"
                    aria-label={`Remove ${acc.label}`}
                    title={`Remove ${acc.label}`}
                    onClick={() => {
                      if (confirm(`Remove email account "${acc.label}"?`)) deleteMutation.mutate(acc.id);
                    }}
                  >
                    <DeleteOutlineIcon sx={{ fontSize: 14 }} />
                  </NeoButton>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Connect / Edit Modal */}
      {modalOpen && (
        <div
          onClick={() => setModalOpen(false)}
          style={{
            position: "fixed",
            inset: 0,
            background: scrim,
            zIndex: 1300,
            display: "grid",
            placeItems: "center",
            padding: 16,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "min(620px, 100%)",
              maxHeight: "90vh",
              overflowY: "auto",
              background: color.bg,
              border: `3px solid ${color.ink}`,
              boxShadow: shadow.md,
              padding: 24,
              display: "flex",
              flexDirection: "column",
              gap: 16,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h2 style={{ margin: 0, fontFamily: font.head, fontSize: 22, color: color.ink }}>
                {editing ? "EDIT EMAIL ACCOUNT" : "CONNECT EMAIL ACCOUNT"}
              </h2>
              <button
                type="button"
                aria-label="Close modal"
                onClick={() => setModalOpen(false)}
                style={{ border: `2px solid ${color.ink}`, background: color.white, width: 32, height: 32, display: "grid", placeItems: "center", cursor: "pointer", color: color.ink }}
              >
                <CloseIcon sx={{ fontSize: 18 }} />
              </button>
            </div>

            {!editing && (
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {(
                  [
                    { id: "google", label: "Sign in with Google", bg: color.yellow },
                    { id: "gmail_smtp", label: "Gmail App Password", bg: color.orange },
                    { id: "smtp_imap", label: "Custom SMTP / IMAP", bg: color.blue },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setTab(item.id);
                      setFormError(null);
                      if (item.id === "gmail_smtp") {
                        setForm((f) => ({
                          ...f,
                          provider: "gmail_smtp",
                          smtpHost: "smtp.gmail.com",
                          smtpPort: 465,
                          smtpSecurity: "ssl",
                          imapHost: "imap.gmail.com",
                          imapPort: 993,
                          imapSecurity: "ssl",
                        }));
                      } else if (item.id === "smtp_imap") {
                        setForm((f) => ({
                          ...f,
                          provider: "smtp_imap",
                          smtpHost: f.smtpHost === "smtp.gmail.com" ? "" : f.smtpHost,
                          smtpPort: 587,
                          smtpSecurity: "starttls",
                          imapHost: f.imapHost === "imap.gmail.com" ? "" : f.imapHost,
                        }));
                      }
                    }}
                    style={{
                      border: `3px solid ${color.ink}`,
                      background: tab === item.id ? item.bg : color.white,
                      color: tab === item.id && item.id === "smtp_imap" ? color.white : color.ink,
                      padding: "6px 12px",
                      fontFamily: font.body,
                      fontWeight: 700,
                      fontSize: 11.5,
                      textTransform: "uppercase",
                      cursor: "pointer",
                    }}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            )}

            {formError && <InlineWarning>{formError}</InlineWarning>}

            {!editing && tab === "google" ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                <p style={{ margin: 0, fontFamily: font.body, fontSize: 13, color: color.ink }}>
                  Authorize this app with Google OAuth2 to send emails via the Gmail API and detect replies and bounces automatically (no password stored).
                </p>
                <div>
                  <label style={labelStyle}>Account Label (Optional)</label>
                  <input
                    value={googleLabel}
                    onChange={(e) => setGoogleLabel(e.target.value)}
                    placeholder="e.g. Sales Gmail"
                    style={inputStyle}
                  />
                </div>
                {!config?.googleOAuthConfigured && (
                  <InlineWarning>
                    <div style={{ fontSize: 12 }}>
                      <strong>Google OAuth is not configured on the server yet.</strong> Add{" "}
                      <code>GOOGLE_OAUTH_CLIENT_ID</code> and <code>GOOGLE_OAUTH_CLIENT_SECRET</code> to{" "}
                      <code>backend/.env</code> (redirect URI:{" "}
                      <code>{config?.googleRedirectUri ?? "/api/marketing/accounts/gmail/callback"}</code>),
                      or switch to the <strong>Gmail App Password</strong> tab to connect right now.
                    </div>
                  </InlineWarning>
                )}
                <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                  <NeoButton variant="secondary" onClick={() => setModalOpen(false)}>
                    Cancel
                  </NeoButton>
                  <NeoButton
                    disabled={!config?.googleOAuthConfigured}
                    loading={googleAuthMutation.isPending}
                    onClick={() => googleAuthMutation.mutate()}
                  >
                    <GoogleIcon sx={{ fontSize: 18, mr: 0.75 }} />
                    Continue with Google
                  </NeoButton>
                </div>
              </div>
            ) : (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setFormError(null);
                  saveMutation.mutate();
                }}
                style={{ display: "flex", flexDirection: "column", gap: 12 }}
              >
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                  <div>
                    <label style={labelStyle}>Account Label *</label>
                    <input
                      required
                      value={form.label}
                      onChange={(e) => setForm({ ...form, label: e.target.value })}
                      placeholder={tab === "gmail_smtp" ? "Main Gmail" : "Company Outreach"}
                      style={inputStyle}
                    />
                  </div>
                  <div>
                    <label style={labelStyle}>Email Address *</label>
                    <input
                      required
                      type="email"
                      disabled={Boolean(editing)}
                      value={form.emailAddress}
                      onChange={(e) => setForm({ ...form, emailAddress: e.target.value })}
                      placeholder={tab === "gmail_smtp" ? "you@gmail.com" : "alex@yourdomain.com"}
                      style={inputStyle}
                    />
                  </div>
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                  <div>
                    <label style={labelStyle}>Sender Display Name</label>
                    <input
                      value={form.senderName ?? ""}
                      onChange={(e) => setForm({ ...form, senderName: e.target.value })}
                      placeholder="Alex Rivera"
                      style={inputStyle}
                    />
                  </div>
                  <div>
                    <label style={labelStyle}>Daily Send Limit</label>
                    <input
                      type="number"
                      min={1}
                      max={5000}
                      value={form.dailySendLimit ?? 50}
                      onChange={(e) => setForm({ ...form, dailySendLimit: Number(e.target.value) })}
                      style={inputStyle}
                    />
                  </div>
                  <div>
                    <label style={labelStyle}>Min Interval (sec)</label>
                    <input
                      type="number"
                      min={0}
                      max={3600}
                      value={form.minSendIntervalS ?? 60}
                      onChange={(e) => setForm({ ...form, minSendIntervalS: Number(e.target.value) })}
                      style={inputStyle}
                    />
                  </div>
                </div>

                {(!editing || editing.provider !== "gmail_oauth") && (
                  <>
                    <div style={{ border: `2px solid ${color.ink}`, background: color.white, padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
                      <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
                        SMTP (Outgoing) {tab === "gmail_smtp" ? "— pre-filled for Gmail" : ""}
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr 1fr", gap: 8 }}>
                        <div>
                          <label style={labelStyle}>SMTP Host</label>
                          <input
                            required
                            value={form.smtpHost ?? ""}
                            onChange={(e) => setForm({ ...form, smtpHost: e.target.value })}
                            placeholder="smtp.domain.com"
                            style={inputStyle}
                          />
                        </div>
                        <div>
                          <label style={labelStyle}>Port</label>
                          <input
                            type="number"
                            value={form.smtpPort ?? 587}
                            onChange={(e) => setForm({ ...form, smtpPort: Number(e.target.value) })}
                            style={inputStyle}
                          />
                        </div>
                        <div>
                          <label style={labelStyle}>Security</label>
                          <select
                            value={form.smtpSecurity ?? "starttls"}
                            onChange={(e) =>
                              setForm({ ...form, smtpSecurity: e.target.value as "ssl" | "starttls" | "none" })
                            }
                            style={inputStyle}
                          >
                            <option value="ssl">SSL/TLS</option>
                            <option value="starttls">STARTTLS</option>
                            <option value="none">None</option>
                          </select>
                        </div>
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                        <div>
                          <label style={labelStyle}>SMTP Username</label>
                          <input
                            value={form.smtpUsername ?? ""}
                            onChange={(e) => setForm({ ...form, smtpUsername: e.target.value })}
                            placeholder="Defaults to email address"
                            style={inputStyle}
                          />
                        </div>
                        <div>
                          <label style={labelStyle}>
                            {tab === "gmail_smtp" ? "Gmail App Password *" : "SMTP Password *"}
                            {editing ? " (leave blank to keep)" : ""}
                          </label>
                          <input
                            type="password"
                            required={!editing}
                            value={form.smtpPassword}
                            onChange={(e) => setForm({ ...form, smtpPassword: e.target.value })}
                            placeholder={tab === "gmail_smtp" ? "16-char app password" : "••••••••"}
                            style={inputStyle}
                          />
                        </div>
                      </div>
                    </div>

                    <div style={{ border: `2px solid ${color.ink}`, background: color.white, padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
                          IMAP (Reply & Bounce Detection)
                        </span>
                        <label style={{ display: "flex", alignItems: "center", gap: 6, fontFamily: font.body, fontSize: 11.5, cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={sameImapCreds}
                            onChange={(e) => setSameImapCreds(e.target.checked)}
                          />
                          Same login as SMTP
                        </label>
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr 1fr", gap: 8 }}>
                        <div>
                          <label style={labelStyle}>IMAP Host</label>
                          <input
                            value={form.imapHost ?? ""}
                            onChange={(e) => setForm({ ...form, imapHost: e.target.value })}
                            placeholder="imap.domain.com"
                            style={inputStyle}
                          />
                        </div>
                        <div>
                          <label style={labelStyle}>Port</label>
                          <input
                            type="number"
                            value={form.imapPort ?? 993}
                            onChange={(e) => setForm({ ...form, imapPort: Number(e.target.value) })}
                            style={inputStyle}
                          />
                        </div>
                        <div>
                          <label style={labelStyle}>Security</label>
                          <select
                            value={form.imapSecurity ?? "ssl"}
                            onChange={(e) =>
                              setForm({ ...form, imapSecurity: e.target.value as "ssl" | "starttls" | "none" })
                            }
                            style={inputStyle}
                          >
                            <option value="ssl">SSL/TLS</option>
                            <option value="starttls">STARTTLS</option>
                            <option value="none">None</option>
                          </select>
                        </div>
                      </div>
                      {!sameImapCreds && (
                        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                          <div>
                            <label style={labelStyle}>IMAP Username</label>
                            <input
                              value={form.imapUsername ?? ""}
                              onChange={(e) => setForm({ ...form, imapUsername: e.target.value })}
                              style={inputStyle}
                            />
                          </div>
                          <div>
                            <label style={labelStyle}>IMAP Password</label>
                            <input
                              type="password"
                              value={form.imapPassword ?? ""}
                              onChange={(e) => setForm({ ...form, imapPassword: e.target.value })}
                              style={inputStyle}
                            />
                          </div>
                        </div>
                      )}
                    </div>
                  </>
                )}

                <div style={{ border: `2px solid ${color.ink}`, background: color.sand, padding: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                  <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, fontWeight: 700, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={Boolean(form.warmupEnabled)}
                      onChange={(e) => setForm({ ...form, warmupEnabled: e.target.checked })}
                    />
                    Enable warmup ramp-up &amp; bounce circuit breaker
                  </label>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8 }}>
                    <div>
                      <label style={labelStyle}>Start Cap/Day</label>
                      <input
                        type="number"
                        min={1}
                        max={500}
                        value={form.warmupStartLimit ?? 10}
                        onChange={(e) => setForm({ ...form, warmupStartLimit: Number(e.target.value) })}
                        style={inputStyle}
                      />
                    </div>
                    <div>
                      <label style={labelStyle}>+Per Day</label>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={form.warmupDailyIncrement ?? 5}
                        onChange={(e) => setForm({ ...form, warmupDailyIncrement: Number(e.target.value) })}
                        style={inputStyle}
                      />
                    </div>
                    <div>
                      <label style={labelStyle}>Bounce Pause %</label>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={form.bouncePauseThresholdPct ?? 5}
                        onChange={(e) => setForm({ ...form, bouncePauseThresholdPct: Number(e.target.value) })}
                        style={inputStyle}
                      />
                    </div>
                  </div>
                </div>

                <div>
                  <label style={labelStyle}>Plain-Text Signature (appended automatically)</label>
                  <textarea
                    rows={3}
                    value={form.signatureText ?? ""}
                    onChange={(e) => setForm({ ...form, signatureText: e.target.value })}
                    placeholder={"Best,\nAlex Rivera\nAcme Agency"}
                    style={{ ...inputStyle, resize: "vertical" }}
                  />
                </div>

                {!editing && (
                  <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={form.verifyOnSave ?? true}
                      onChange={(e) => setForm({ ...form, verifyOnSave: e.target.checked })}
                    />
                    Verify SMTP & IMAP login before saving
                  </label>
                )}

                <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 4 }}>
                  <NeoButton variant="secondary" onClick={() => setModalOpen(false)}>
                    Cancel
                  </NeoButton>
                  <NeoButton type="submit" loading={saveMutation.isPending}>
                    <CheckCircleIcon sx={{ fontSize: 16, mr: 0.5 }} />
                    {editing ? "Save Changes" : "Connect Account"}
                  </NeoButton>
                </div>
              </form>
            )}
          </div>
        </div>
      )}

      {/* Send Test Email Modal */}
      {testSendTarget && (
        <div
          onClick={() => setTestSendTarget(null)}
          style={{
            position: "fixed",
            inset: 0,
            background: scrim,
            zIndex: 1300,
            display: "grid",
            placeItems: "center",
            padding: 16,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "min(440px, 100%)",
              background: color.bg,
              border: `3px solid ${color.ink}`,
              boxShadow: shadow.md,
              padding: 20,
              display: "flex",
              flexDirection: "column",
              gap: 12,
            }}
          >
            <h3 style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink }}>
              SEND TEST EMAIL
            </h3>
            <div style={{ fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
              From: <strong>{testSendTarget.emailAddress}</strong>
            </div>
            <div>
              <label style={labelStyle}>Recipient Email</label>
              <input
                type="email"
                value={testSendTo}
                onChange={(e) => setTestSendTo(e.target.value)}
                placeholder="you@example.com"
                style={inputStyle}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <NeoButton size="sm" variant="secondary" onClick={() => setTestSendTarget(null)}>
                Cancel
              </NeoButton>
              <NeoButton
                size="sm"
                loading={testSendMutation.isPending}
                disabled={!testSendTo.trim()}
                onClick={() => testSendMutation.mutate()}
              >
                Send Test
              </NeoButton>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
