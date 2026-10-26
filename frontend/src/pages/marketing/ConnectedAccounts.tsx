import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import AddIcon from "@mui/icons-material/Add";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import CloseIcon from "@mui/icons-material/Close";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import EditIcon from "@mui/icons-material/Edit";
import EmailIcon from "@mui/icons-material/Email";
import FacebookIcon from "@mui/icons-material/Facebook";
import GoogleIcon from "@mui/icons-material/Google";
import HubIcon from "@mui/icons-material/Hub";
import InstagramIcon from "@mui/icons-material/Instagram";
import LinkedInIcon from "@mui/icons-material/LinkedIn";
import LoginIcon from "@mui/icons-material/Login";
import SendIcon from "@mui/icons-material/Send";
import SyncIcon from "@mui/icons-material/Sync";
import UploadFileIcon from "@mui/icons-material/UploadFile";
import { marketingApi, type SmtpAccountPayload } from "../../api/marketing";
import type { EmailAccount, SocialAccount, SocialAccountPlatform } from "../../types";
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

type AccountFilter = "all" | "email" | SocialAccountPlatform;
type ConnectTab = "google" | "gmail_smtp" | "smtp_imap" | SocialAccountPlatform;

const EMAIL_PROVIDER_META: Record<string, { label: string; bg: string }> = {
  gmail_oauth: { label: "Gmail OAuth", bg: color.yellow },
  gmail_smtp: { label: "Gmail App PW", bg: color.orange },
  smtp_imap: { label: "SMTP / IMAP", bg: color.blue },
};

const SOCIAL_PLATFORM_META: Record<
  SocialAccountPlatform,
  { label: string; bg: string; Icon: typeof FacebookIcon; domainHint: string }
> = {
  facebook: { label: "Facebook", bg: "#bfdbfe", Icon: FacebookIcon, domainHint: "facebook.com" },
  instagram: { label: "Instagram", bg: "#fbcfe8", Icon: InstagramIcon, domainHint: "instagram.com" },
  linkedin: { label: "LinkedIn", bg: "#93c5fd", Icon: LinkedInIcon, domainHint: "linkedin.com" },
};

const EMPTY_EMAIL_FORM: SmtpAccountPayload = {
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

function isSocialTab(tab: ConnectTab): tab is SocialAccountPlatform {
  return tab === "facebook" || tab === "instagram" || tab === "linkedin";
}

function socialStatusBadge(status: SocialAccount["status"]): { label: string; bg: string } {
  switch (status) {
    case "connected":
      return { label: "✓ CONNECTED", bg: color.green };
    case "needs_reauth":
      return { label: "NEEDS RE-AUTH", bg: color.orange };
    case "rate_limited":
      return { label: "RATE LIMITED", bg: color.yellow };
    case "error":
      return { label: "ERROR", bg: color.pink };
    default:
      return { label: "DISABLED", bg: color.sand };
  }
}

export default function ConnectedAccounts() {
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [filter, setFilter] = useState<AccountFilter>("all");

  // Modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [tab, setTab] = useState<ConnectTab>("google");
  const [editingEmail, setEditingEmail] = useState<EmailAccount | null>(null);
  const [editingSocial, setEditingSocial] = useState<SocialAccount | null>(null);
  const [reauthSocial, setReauthSocial] = useState<SocialAccount | null>(null);

  // Email form state
  const [googleLabel, setGoogleLabel] = useState("");
  const [emailForm, setEmailForm] = useState<SmtpAccountPayload>(EMPTY_EMAIL_FORM);
  const [sameImapCreds, setSameImapCreds] = useState(true);
  const [testSendTarget, setTestSendTarget] = useState<EmailAccount | null>(null);
  const [testSendTo, setTestSendTo] = useState("");

  // Social form state
  const [socialMethod, setSocialMethod] = useState<"interactive" | "import">("import");
  const [socialLabel, setSocialLabel] = useState("");
  const [socialHandle, setSocialHandle] = useState("");
  const [socialDailyLimit, setSocialDailyLimit] = useState(25);
  const [socialMinInterval, setSocialMinInterval] = useState(90);
  const [socialSessionJson, setSocialSessionJson] = useState("");
  const [socialVerifyOnSave, setSocialVerifyOnSave] = useState(false);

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

  const { data: emailData, isLoading: loadingEmail } = useQuery({
    queryKey: ["marketing-accounts"],
    queryFn: marketingApi.listAccounts,
  });

  const { data: socialData, isLoading: loadingSocial } = useQuery({
    queryKey: ["marketing-social-accounts"],
    queryFn: () => marketingApi.listSocialAccounts(),
  });

  const emailAccounts = emailData?.items ?? [];
  const socialAccounts = socialData?.items ?? [];
  const interactiveAvailable = Boolean(socialData?.interactiveLoginAvailable);
  const isLoading = loadingEmail || loadingSocial;

  const visibleEmailAccounts =
    filter === "all" || filter === "email" ? emailAccounts : [];
  const visibleSocialAccounts =
    filter === "all"
      ? socialAccounts
      : filter === "email"
        ? []
        : socialAccounts.filter((a) => a.platform === filter);

  const openCreate = (initialTab: ConnectTab = "google") => {
    setEditingEmail(null);
    setEditingSocial(null);
    setReauthSocial(null);
    setFormError(null);
    setTab(initialTab);
    setSameImapCreds(true);
    setEmailForm({
      ...EMPTY_EMAIL_FORM,
      provider: initialTab === "gmail_smtp" ? "gmail_smtp" : "smtp_imap",
      smtpHost: initialTab === "gmail_smtp" ? "smtp.gmail.com" : "",
      smtpPort: initialTab === "gmail_smtp" ? 465 : 587,
      smtpSecurity: initialTab === "gmail_smtp" ? "ssl" : "starttls",
      imapHost: initialTab === "gmail_smtp" ? "imap.gmail.com" : "",
      imapPort: 993,
      imapSecurity: "ssl",
    });
    setSocialMethod(interactiveAvailable ? "interactive" : "import");
    setSocialLabel("");
    setSocialHandle("");
    setSocialDailyLimit(socialData?.defaults?.dailyScrapeLimit ?? 25);
    setSocialMinInterval(socialData?.defaults?.minIntervalS ?? 90);
    setSocialSessionJson("");
    setSocialVerifyOnSave(false);
    setModalOpen(true);
  };

  const openEditEmail = (acc: EmailAccount) => {
    setEditingEmail(acc);
    setEditingSocial(null);
    setReauthSocial(null);
    setFormError(null);
    setTab(acc.provider === "gmail_smtp" ? "gmail_smtp" : "smtp_imap");
    setEmailForm({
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

  const openEditSocial = (acc: SocialAccount) => {
    setEditingEmail(null);
    setEditingSocial(acc);
    setReauthSocial(null);
    setFormError(null);
    setTab(acc.platform);
    setSocialLabel(acc.label);
    setSocialHandle(acc.accountHandle ?? "");
    setSocialDailyLimit(acc.dailyScrapeLimit);
    setSocialMinInterval(acc.minIntervalS);
    setModalOpen(true);
  };

  const openReauthSocial = (acc: SocialAccount) => {
    setEditingEmail(null);
    setEditingSocial(null);
    setReauthSocial(acc);
    setFormError(null);
    setTab(acc.platform);
    setSocialMethod(interactiveAvailable ? "interactive" : "import");
    setSocialSessionJson("");
    setSocialVerifyOnSave(false);
    setModalOpen(true);
  };

  const handleSessionFileUpload = (file: File | undefined) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => setSocialSessionJson(String(reader.result ?? ""));
    reader.readAsText(file);
  };

  // ---------------- Email mutations
  const googleAuthMutation = useMutation({
    mutationFn: () => marketingApi.getGmailAuthUrl(googleLabel || undefined),
    onSuccess: (res) => {
      window.location.href = res.url;
    },
    onError: (err: Error) => setFormError(err.message),
  });

  const saveEmailMutation = useMutation({
    mutationFn: async () => {
      if (editingEmail) {
        const patch: Record<string, unknown> = {
          label: emailForm.label,
          senderName: emailForm.senderName,
          signatureText: emailForm.signatureText,
          dailySendLimit: emailForm.dailySendLimit,
          minSendIntervalS: emailForm.minSendIntervalS,
          warmupEnabled: emailForm.warmupEnabled,
          warmupStartLimit: Number(emailForm.warmupStartLimit ?? 10),
          warmupDailyIncrement: Number(emailForm.warmupDailyIncrement ?? 5),
          bouncePauseThresholdPct: Number(emailForm.bouncePauseThresholdPct ?? 5),
        };
        if (editingEmail.provider !== "gmail_oauth") {
          patch.smtpHost = emailForm.smtpHost;
          patch.smtpPort = Number(emailForm.smtpPort);
          patch.smtpSecurity = emailForm.smtpSecurity;
          patch.smtpUsername = emailForm.smtpUsername;
          patch.imapHost = emailForm.imapHost;
          patch.imapPort = Number(emailForm.imapPort);
          patch.imapSecurity = emailForm.imapSecurity;
          patch.imapUsername = sameImapCreds ? emailForm.smtpUsername : emailForm.imapUsername;
          if (emailForm.smtpPassword) patch.smtpPassword = emailForm.smtpPassword;
          if (emailForm.imapPassword) patch.imapPassword = emailForm.imapPassword;
        }
        return marketingApi.updateAccount(editingEmail.id, patch);
      }
      const payload: SmtpAccountPayload = {
        ...emailForm,
        provider: tab === "gmail_smtp" ? "gmail_smtp" : "smtp_imap",
        smtpPort: Number(emailForm.smtpPort),
        imapPort: Number(emailForm.imapPort),
        imapUsername: sameImapCreds
          ? emailForm.smtpUsername || emailForm.emailAddress
          : emailForm.imapUsername,
        imapPassword: sameImapCreds
          ? emailForm.smtpPassword
          : emailForm.imapPassword || emailForm.smtpPassword,
      };
      return marketingApi.createSmtpAccount(payload);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-accounts"] });
      setModalOpen(false);
      setBanner({
        kind: "ok",
        text: editingEmail ? "Email account updated." : "Email account connected and verified.",
      });
    },
    onError: (err: Error) => setFormError(err.message),
  });

  const testEmailMutation = useMutation({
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

  const deleteEmailMutation = useMutation({
    mutationFn: (id: string) => marketingApi.deleteAccount(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-accounts"] });
      setBanner({ kind: "ok", text: "Email account removed." });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  // ---------------- Social mutations
  const saveSocialMutation = useMutation({
    mutationFn: async () => {
      if (editingSocial) {
        return marketingApi.updateSocialAccount(editingSocial.id, {
          label: socialLabel,
          accountHandle: socialHandle || null,
          dailyScrapeLimit: Number(socialDailyLimit),
          minIntervalS: Number(socialMinInterval),
        });
      }
      if (reauthSocial) {
        return marketingApi.reauthSocialAccount(reauthSocial.id, {
          mode: socialMethod,
          sessionJson: socialMethod === "import" ? socialSessionJson : undefined,
          verifyOnSave: socialVerifyOnSave,
        });
      }
      if (!isSocialTab(tab)) throw new Error("Choose a social platform");
      if (socialMethod === "interactive") {
        return marketingApi.interactiveSocialLogin({
          platform: tab,
          label: socialLabel,
          dailyScrapeLimit: Number(socialDailyLimit),
          minIntervalS: Number(socialMinInterval),
        });
      }
      return marketingApi.importSocialAccount({
        platform: tab,
        label: socialLabel,
        accountHandle: socialHandle || undefined,
        sessionJson: socialSessionJson,
        dailyScrapeLimit: Number(socialDailyLimit),
        minIntervalS: Number(socialMinInterval),
        verifyOnSave: socialVerifyOnSave,
      });
    },
    onSuccess: (acc) => {
      qc.invalidateQueries({ queryKey: ["marketing-social-accounts"] });
      setModalOpen(false);
      setBanner({
        kind: "ok",
        text: editingSocial
          ? `Updated ${acc.label}.`
          : reauthSocial
            ? `Refreshed session for ${acc.label}.`
            : `Connected ${SOCIAL_PLATFORM_META[acc.platform].label} account "${acc.label}".`,
      });
    },
    onError: (err: Error) => setFormError(err.message),
  });

  const verifySocialMutation = useMutation({
    mutationFn: (id: string) => marketingApi.verifySocialAccount(id),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["marketing-social-accounts"] });
      setBanner(
        res.ok
          ? { kind: "ok", text: `${res.account.label} session is active and connected.` }
          : { kind: "err", text: res.error || `${res.account.label} needs re-authentication.` },
      );
    },
    onError: (err: Error) => {
      qc.invalidateQueries({ queryKey: ["marketing-social-accounts"] });
      setBanner({ kind: "err", text: err.message });
    },
  });

  const deleteSocialMutation = useMutation({
    mutationFn: (id: string) => marketingApi.deleteSocialAccount(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["marketing-social-accounts"] });
      setBanner({ kind: "ok", text: "Social account removed." });
    },
    onError: (err: Error) => setBanner({ kind: "err", text: err.message }),
  });

  const totalCount = emailAccounts.length + socialAccounts.length;
  const filterTabs: { id: AccountFilter; label: string; count: number; bg: string }[] = [
    { id: "all", label: "All", count: totalCount, bg: color.yellow },
    { id: "email", label: "Email", count: emailAccounts.length, bg: color.orange },
    {
      id: "facebook",
      label: "Facebook",
      count: socialAccounts.filter((a) => a.platform === "facebook").length,
      bg: SOCIAL_PLATFORM_META.facebook.bg,
    },
    {
      id: "instagram",
      label: "Instagram",
      count: socialAccounts.filter((a) => a.platform === "instagram").length,
      bg: SOCIAL_PLATFORM_META.instagram.bg,
    },
    {
      id: "linkedin",
      label: "LinkedIn",
      count: socialAccounts.filter((a) => a.platform === "linkedin").length,
      bg: SOCIAL_PLATFORM_META.linkedin.bg,
    },
  ];

  const isEditing = Boolean(editingEmail || editingSocial);
  const modalTitle = editingEmail
    ? "EDIT EMAIL ACCOUNT"
    : editingSocial
      ? `EDIT ${SOCIAL_PLATFORM_META[editingSocial.platform].label.toUpperCase()} ACCOUNT`
      : reauthSocial
        ? `RE-LOGIN ${SOCIAL_PLATFORM_META[reauthSocial.platform].label.toUpperCase()}`
        : "CONNECT ACCOUNT";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
      {/* Header */}
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "flex-end", gap: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontFamily: font.head, fontSize: 32, color: color.ink }}>
            CONNECTED ACCOUNTS
          </h1>
          <p style={{ margin: "6px 0 0", fontFamily: font.body, fontSize: 13.5, color: color.ink60, maxWidth: "68ch" }}>
            Manage Gmail &amp; SMTP sender mailboxes plus authenticated Facebook, Instagram, and LinkedIn sessions for top-tier lead enrichment nodes.
          </p>
        </div>
        <NeoButton onClick={() => openCreate(filter === "facebook" || filter === "instagram" || filter === "linkedin" ? filter : "google")}>
          <AddIcon sx={{ fontSize: 18, mr: 0.5 }} />
          Connect Account
        </NeoButton>
      </div>

      {/* Filter Tabs */}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        {filterTabs.map((ft) => {
          const active = filter === ft.id;
          return (
            <button
              key={ft.id}
              type="button"
              onClick={() => setFilter(ft.id)}
              style={{
                border: `3px solid ${color.ink}`,
                background: active ? ft.bg : color.white,
                boxShadow: active ? shadow.sm : "none",
                padding: "6px 14px",
                fontFamily: font.body,
                fontWeight: 700,
                fontSize: 12,
                textTransform: "uppercase",
                color: color.ink,
                cursor: "pointer",
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
              }}
            >
              <span>{ft.label}</span>
              <span
                style={{
                  border: `2px solid ${color.ink}`,
                  background: color.white,
                  padding: "0 5px",
                  fontFamily: font.mono,
                  fontSize: 11,
                }}
              >
                {ft.count}
              </span>
            </button>
          );
        })}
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
            fontSize: 13.5,
            color: color.onAccent,
          }}
        >
          <span>{banner.text}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setBanner(null)}
            style={{ border: "none", background: "transparent", cursor: "pointer", fontWeight: 700, color: color.onAccent, padding: 4, minWidth: 32, minHeight: 32, display: "grid", placeItems: "center" }}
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
      ) : visibleEmailAccounts.length === 0 && visibleSocialAccounts.length === 0 ? (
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
          {filter === "email" ? <EmailIcon sx={{ fontSize: 40, color: color.ink }} /> : <HubIcon sx={{ fontSize: 40, color: color.ink }} />}
          <div style={{ fontFamily: font.head, fontSize: 20, color: color.ink }}>
            {filter === "all" ? "No accounts connected yet" : `No ${filter} accounts connected yet`}
          </div>
          <p style={{ margin: 0, fontFamily: font.body, fontSize: 13.5, color: color.ink60, maxWidth: 500 }}>
            Connect Gmail/SMTP mailboxes for outreach or sign into Facebook, Instagram, and LinkedIn to power social enrichment nodes on your top-tier leads.
          </p>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", justifyContent: "center", marginTop: 6 }}>
            <NeoButton size="sm" onClick={() => openCreate("google")}>
              Sign in with Google
            </NeoButton>
            <NeoButton size="sm" variant="secondary" onClick={() => openCreate("smtp_imap")}>
              SMTP / IMAP
            </NeoButton>
            <NeoButton size="sm" variant="secondary" onClick={() => openCreate("facebook")}>
              Facebook
            </NeoButton>
            <NeoButton size="sm" variant="secondary" onClick={() => openCreate("instagram")}>
              Instagram
            </NeoButton>
            <NeoButton size="sm" variant="secondary" onClick={() => openCreate("linkedin")}>
              LinkedIn
            </NeoButton>
          </div>
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(340px, 1fr))", gap: 18 }}>
          {/* Email Cards */}
          {visibleEmailAccounts.map((acc) => {
            const pmeta = EMAIL_PROVIDER_META[acc.provider] ?? { label: acc.provider, bg: color.sand };
            const cap = acc.effectiveDailyLimit || acc.dailySendLimit;
            const pct = cap > 0 ? Math.min(100, Math.round((acc.sentTodayCount / cap) * 100)) : 0;
            return (
              <div
                key={`email-${acc.id}`}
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
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 6 }}>
                    <span style={{ border: `2px solid ${color.ink}`, background: pmeta.bg, padding: "1px 7px", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
                      {pmeta.label}
                    </span>
                    <span
                      style={{
                        border: `2px solid ${color.ink}`,
                        background: acc.status === "connected" ? color.green : acc.status === "error" ? color.pink : color.sand,
                        padding: "1px 7px",
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 11,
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
                  <div style={{ marginTop: 4, fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                    Min interval: {acc.minSendIntervalS}s
                    {acc.warmupEnabled ? " · Warmup ON" : ""}
                    {acc.imapHost ? ` · IMAP: ${acc.imapHost}` : ""}
                  </div>
                </div>

                {acc.pausedReason && <InlineWarning><span style={{ fontSize: 11.5 }}>{acc.pausedReason}</span></InlineWarning>}
                {acc.lastError && <InlineWarning><span style={{ fontSize: 11.5 }}>{acc.lastError}</span></InlineWarning>}

                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: "auto" }}>
                  <NeoButton
                    size="sm"
                    variant="secondary"
                    loading={testEmailMutation.isPending && testEmailMutation.variables === acc.id}
                    onClick={() => testEmailMutation.mutate(acc.id)}
                  >
                    <SyncIcon sx={{ fontSize: 14, mr: 0.5 }} />
                    Test Login
                  </NeoButton>
                  <NeoButton
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      setTestSendTarget(acc);
                      setTestSendTo(acc.emailAddress);
                    }}
                  >
                    <SendIcon sx={{ fontSize: 14, mr: 0.5 }} />
                    Send Test
                  </NeoButton>
                  <NeoButton size="sm" variant="secondary" aria-label={`Edit ${acc.label}`} onClick={() => openEditEmail(acc)}>
                    <EditIcon sx={{ fontSize: 14 }} />
                  </NeoButton>
                  <NeoButton
                    size="sm"
                    variant="destructive"
                    aria-label={`Remove ${acc.label}`}
                    onClick={() => {
                      if (confirm(`Remove email account "${acc.label}"?`)) deleteEmailMutation.mutate(acc.id);
                    }}
                  >
                    <DeleteOutlineIcon sx={{ fontSize: 14 }} />
                  </NeoButton>
                </div>
              </div>
            );
          })}

          {/* Social Account Cards */}
          {visibleSocialAccounts.map((acc) => {
            const meta = SOCIAL_PLATFORM_META[acc.platform];
            const Icon = meta.Icon;
            const badge = socialStatusBadge(acc.status);
            const pct = acc.dailyScrapeLimit > 0 ? Math.min(100, Math.round((acc.scrapedTodayCount / acc.dailyScrapeLimit) * 100)) : 0;
            return (
              <div
                key={`social-${acc.id}`}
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
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 6 }}>
                    <span
                      style={{
                        border: `2px solid ${color.ink}`,
                        background: meta.bg,
                        padding: "1px 7px",
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 11,
                        textTransform: "uppercase",
                        color: color.onAccent,
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 4,
                      }}
                    >
                      <Icon sx={{ fontSize: 13 }} />
                      {meta.label}
                    </span>
                    <span style={{ border: `2px solid ${color.ink}`, background: badge.bg, padding: "1px 7px", fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.onAccent }}>
                      {badge.label}
                    </span>
                  </div>
                  <div style={{ fontFamily: font.head, fontSize: 17, color: color.ink, overflow: "hidden", textOverflow: "ellipsis" }}>
                    {acc.label}
                  </div>
                  <div style={{ fontFamily: font.mono, fontSize: 12, color: color.ink60 }}>
                    {acc.accountHandle ? acc.accountHandle : `Encrypted ${meta.label} session`}
                  </div>
                </div>

                <div style={{ border: `2px solid ${color.ink}`, background: color.sand, padding: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontFamily: font.body, fontWeight: 700, fontSize: 11, color: color.ink, marginBottom: 4 }}>
                    <span>PROFILES TODAY</span>
                    <span>{acc.scrapedTodayCount} / {acc.dailyScrapeLimit}</span>
                  </div>
                  <div style={{ height: 8, background: color.white, border: `2px solid ${color.ink}` }}>
                    <div style={{ height: "100%", width: `${pct}%`, background: pct >= 90 ? color.pink : color.green }} />
                  </div>
                  <div style={{ marginTop: 4, fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                    Min interval: {acc.minIntervalS}s
                    {acc.lastVerifiedAt ? ` · Verified ${new Date(acc.lastVerifiedAt).toLocaleDateString()}` : " · Unverified"}
                  </div>
                </div>

                {acc.lastError && <InlineWarning><span style={{ fontSize: 11.5 }}>{acc.lastError}</span></InlineWarning>}

                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: "auto" }}>
                  <NeoButton
                    size="sm"
                    variant="secondary"
                    loading={verifySocialMutation.isPending && verifySocialMutation.variables === acc.id}
                    onClick={() => verifySocialMutation.mutate(acc.id)}
                  >
                    <SyncIcon sx={{ fontSize: 14, mr: 0.5 }} />
                    Verify
                  </NeoButton>
                  <NeoButton size="sm" variant="secondary" onClick={() => openReauthSocial(acc)}>
                    <LoginIcon sx={{ fontSize: 14, mr: 0.5 }} />
                    Re-login
                  </NeoButton>
                  <NeoButton size="sm" variant="secondary" aria-label={`Edit ${acc.label}`} onClick={() => openEditSocial(acc)}>
                    <EditIcon sx={{ fontSize: 14 }} />
                  </NeoButton>
                  <NeoButton
                    size="sm"
                    variant="destructive"
                    aria-label={`Remove ${acc.label}`}
                    onClick={() => {
                      if (confirm(`Remove ${meta.label} account "${acc.label}"?`)) deleteSocialMutation.mutate(acc.id);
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

      {/* Connect / Edit / Re-auth Modal */}
      {modalOpen && (
        <div
          className="neo-scrim-enter"
          onClick={() => setModalOpen(false)}
          style={{ position: "fixed", inset: 0, background: scrim, zIndex: 1300, display: "grid", placeItems: "center", padding: 16 }}
        >
          <div
            className="neo-modal-enter"
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "min(660px, 100%)",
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
                {modalTitle}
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

            {!isEditing && !reauthSocial && (
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {(
                  [
                    { id: "google", label: "Google OAuth", bg: color.yellow },
                    { id: "gmail_smtp", label: "Gmail App PW", bg: color.orange },
                    { id: "smtp_imap", label: "SMTP / IMAP", bg: color.blue },
                    { id: "facebook", label: "Facebook", bg: SOCIAL_PLATFORM_META.facebook.bg },
                    { id: "instagram", label: "Instagram", bg: SOCIAL_PLATFORM_META.instagram.bg },
                    { id: "linkedin", label: "LinkedIn", bg: SOCIAL_PLATFORM_META.linkedin.bg },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setTab(item.id);
                      setFormError(null);
                      if (item.id === "gmail_smtp") {
                        setEmailForm((f) => ({ ...f, provider: "gmail_smtp", smtpHost: "smtp.gmail.com", smtpPort: 465, smtpSecurity: "ssl", imapHost: "imap.gmail.com", imapPort: 993, imapSecurity: "ssl" }));
                      } else if (item.id === "smtp_imap") {
                        setEmailForm((f) => ({ ...f, provider: "smtp_imap", smtpHost: f.smtpHost === "smtp.gmail.com" ? "" : f.smtpHost, smtpPort: 587, smtpSecurity: "starttls", imapHost: f.imapHost === "imap.gmail.com" ? "" : f.imapHost }));
                      }
                    }}
                    style={{
                      border: `3px solid ${color.ink}`,
                      background: tab === item.id ? item.bg : color.white,
                      color: tab === item.id && item.id === "smtp_imap" ? color.white : color.ink,
                      padding: "6px 10px",
                      fontFamily: font.body,
                      fontWeight: 700,
                      fontSize: 11,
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

            {/* Social Create / Edit / Reauth */}
            {isSocialTab(tab) ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setFormError(null);
                  saveSocialMutation.mutate();
                }}
                style={{ display: "flex", flexDirection: "column", gap: 12 }}
              >
                {!editingSocial && (
                  <InlineWarning>
                    <div style={{ fontSize: 12 }}>
                      <strong>Use a dedicated account with low caps.</strong> Automated profile visits can violate{" "}
                      {SOCIAL_PLATFORM_META[tab].label} Terms of Service and risk account locks. No password is stored —
                      only your encrypted browser session cookies.
                    </div>
                  </InlineWarning>
                )}

                {!reauthSocial && (
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                    <div>
                      <label style={labelStyle}>Account Label *</label>
                      <input
                        required
                        value={socialLabel}
                        onChange={(e) => setSocialLabel(e.target.value)}
                        placeholder={`e.g. Research ${SOCIAL_PLATFORM_META[tab].label}`}
                        style={inputStyle}
                      />
                    </div>
                    <div>
                      <label style={labelStyle}>Handle / Display Name (Optional)</label>
                      <input
                        value={socialHandle}
                        onChange={(e) => setSocialHandle(e.target.value)}
                        placeholder={tab === "instagram" ? "@username" : "Account name"}
                        style={inputStyle}
                      />
                    </div>
                  </div>
                )}

                {!reauthSocial && (
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                    <div>
                      <label style={labelStyle}>Daily Profile Limit (1–200)</label>
                      <input
                        type="number"
                        min={1}
                        max={200}
                        value={socialDailyLimit}
                        onChange={(e) => setSocialDailyLimit(Number(e.target.value))}
                        style={inputStyle}
                      />
                    </div>
                    <div>
                      <label style={labelStyle}>Min Interval Between Visits (sec)</label>
                      <input
                        type="number"
                        min={30}
                        max={3600}
                        value={socialMinInterval}
                        onChange={(e) => setSocialMinInterval(Number(e.target.value))}
                        style={inputStyle}
                      />
                    </div>
                  </div>
                )}

                {!editingSocial && (
                  <>
                    <div style={{ display: "flex", gap: 8 }}>
                      <button
                        type="button"
                        disabled={!interactiveAvailable}
                        onClick={() => setSocialMethod("interactive")}
                        style={{
                          flex: 1,
                          border: `2.5px solid ${color.ink}`,
                          background: socialMethod === "interactive" ? color.yellow : color.white,
                          opacity: interactiveAvailable ? 1 : 0.55,
                          padding: "8px 10px",
                          fontFamily: font.body,
                          fontWeight: 700,
                          fontSize: 12,
                          cursor: interactiveAvailable ? "pointer" : "not-allowed",
                        }}
                      >
                        <LoginIcon sx={{ fontSize: 15, verticalAlign: "middle", mr: 0.5 }} />
                        Interactive Browser Login
                      </button>
                      <button
                        type="button"
                        onClick={() => setSocialMethod("import")}
                        style={{
                          flex: 1,
                          border: `2.5px solid ${color.ink}`,
                          background: socialMethod === "import" ? color.yellow : color.white,
                          padding: "8px 10px",
                          fontFamily: font.body,
                          fontWeight: 700,
                          fontSize: 12,
                          cursor: "pointer",
                        }}
                      >
                        <UploadFileIcon sx={{ fontSize: 15, verticalAlign: "middle", mr: 0.5 }} />
                        Import Session / Cookies JSON
                      </button>
                    </div>

                    {!interactiveAvailable && (
                      <div style={{ fontFamily: font.mono, fontSize: 11.5, color: color.ink60 }}>
                        Interactive browser login is disabled on headless/Docker servers. Export cookies from a logged-in{" "}
                        {SOCIAL_PLATFORM_META[tab].domainHint} browser tab (JSON array or Playwright storageState) and paste or upload below.
                      </div>
                    )}

                    {socialMethod === "interactive" ? (
                      <div style={{ border: `2px solid ${color.ink}`, background: color.sand, padding: 12, fontFamily: font.body, fontSize: 12.5, color: color.ink }}>
                        Clicking <strong>Launch Browser &amp; Save</strong> opens a visible Chromium window on the server host.
                        Sign into {SOCIAL_PLATFORM_META[tab].label} (including any 2FA or verification prompt) — once logged in, the session is encrypted and saved automatically.
                      </div>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                          <label style={{ ...labelStyle, marginBottom: 0 }}>
                            Session JSON ({SOCIAL_PLATFORM_META[tab].domainHint} cookies) *
                          </label>
                          <label style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11.5, color: color.ink, cursor: "pointer", textDecoration: "underline" }}>
                            Upload .json file
                            <input
                              type="file"
                              accept=".json,application/json"
                              style={{ display: "none" }}
                              onChange={(e) => handleSessionFileUpload(e.target.files?.[0])}
                            />
                          </label>
                        </div>
                        <textarea
                          required
                          rows={6}
                          value={socialSessionJson}
                          onChange={(e) => setSocialSessionJson(e.target.value)}
                          placeholder='{"cookies": [{"name": "...", "value": "...", "domain": ".linkedin.com", "path": "/"}]}'
                          style={{ ...inputStyle, fontFamily: font.mono, fontSize: 11.5, resize: "vertical" }}
                        />
                        <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={socialVerifyOnSave}
                            onChange={(e) => setSocialVerifyOnSave(e.target.checked)}
                          />
                          Verify session immediately via headless browser check
                        </label>
                      </div>
                    )}
                  </>
                )}

                <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 4 }}>
                  <NeoButton variant="secondary" onClick={() => setModalOpen(false)}>
                    Cancel
                  </NeoButton>
                  <NeoButton type="submit" loading={saveSocialMutation.isPending}>
                    <CheckCircleIcon sx={{ fontSize: 16, mr: 0.5 }} />
                    {editingSocial
                      ? "Save Changes"
                      : socialMethod === "interactive"
                        ? "Launch Browser & Save"
                        : reauthSocial
                          ? "Update Session"
                          : "Connect Account"}
                  </NeoButton>
                </div>
              </form>
            ) : !editingEmail && tab === "google" ? (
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
                      or switch to the <strong>Gmail App PW</strong> tab to connect right now.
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
                  saveEmailMutation.mutate();
                }}
                style={{ display: "flex", flexDirection: "column", gap: 12 }}
              >
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                  <div>
                    <label style={labelStyle}>Account Label *</label>
                    <input required value={emailForm.label} onChange={(e) => setEmailForm({ ...emailForm, label: e.target.value })} placeholder={tab === "gmail_smtp" ? "Main Gmail" : "Company Outreach"} style={inputStyle} />
                  </div>
                  <div>
                    <label style={labelStyle}>Email Address *</label>
                    <input required type="email" disabled={Boolean(editingEmail)} value={emailForm.emailAddress} onChange={(e) => setEmailForm({ ...emailForm, emailAddress: e.target.value })} placeholder={tab === "gmail_smtp" ? "you@gmail.com" : "alex@yourdomain.com"} style={inputStyle} />
                  </div>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                  <div>
                    <label style={labelStyle}>Sender Display Name</label>
                    <input value={emailForm.senderName ?? ""} onChange={(e) => setEmailForm({ ...emailForm, senderName: e.target.value })} placeholder="Alex Rivera" style={inputStyle} />
                  </div>
                  <div>
                    <label style={labelStyle}>Daily Send Limit</label>
                    <input type="number" min={1} max={5000} value={emailForm.dailySendLimit ?? 50} onChange={(e) => setEmailForm({ ...emailForm, dailySendLimit: Number(e.target.value) })} style={inputStyle} />
                  </div>
                  <div>
                    <label style={labelStyle}>Min Interval (sec)</label>
                    <input type="number" min={0} max={3600} value={emailForm.minSendIntervalS ?? 60} onChange={(e) => setEmailForm({ ...emailForm, minSendIntervalS: Number(e.target.value) })} style={inputStyle} />
                  </div>
                </div>
                {(!editingEmail || editingEmail.provider !== "gmail_oauth") && (
                  <>
                    <div style={{ border: `2px solid ${color.ink}`, background: color.white, padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
                      <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
                        SMTP (Outgoing)
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr 1fr", gap: 8 }}>
                        <div>
                          <label style={labelStyle}>SMTP Host</label>
                          <input required value={emailForm.smtpHost ?? ""} onChange={(e) => setEmailForm({ ...emailForm, smtpHost: e.target.value })} placeholder="smtp.domain.com" style={inputStyle} />
                        </div>
                        <div>
                          <label style={labelStyle}>Port</label>
                          <input type="number" value={emailForm.smtpPort ?? 587} onChange={(e) => setEmailForm({ ...emailForm, smtpPort: Number(e.target.value) })} style={inputStyle} />
                        </div>
                        <div>
                          <label style={labelStyle}>Security</label>
                          <select value={emailForm.smtpSecurity ?? "starttls"} onChange={(e) => setEmailForm({ ...emailForm, smtpSecurity: e.target.value as "ssl" | "starttls" | "none" })} style={inputStyle}>
                            <option value="ssl">SSL/TLS</option>
                            <option value="starttls">STARTTLS</option>
                            <option value="none">None</option>
                          </select>
                        </div>
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                        <div>
                          <label style={labelStyle}>SMTP Username</label>
                          <input value={emailForm.smtpUsername ?? ""} onChange={(e) => setEmailForm({ ...emailForm, smtpUsername: e.target.value })} placeholder="Defaults to email address" style={inputStyle} />
                        </div>
                        <div>
                          <label style={labelStyle}>
                            {tab === "gmail_smtp" ? "Gmail App Password *" : "SMTP Password *"}
                            {editingEmail ? " (blank to keep)" : ""}
                          </label>
                          <input type="password" required={!editingEmail} value={emailForm.smtpPassword} onChange={(e) => setEmailForm({ ...emailForm, smtpPassword: e.target.value })} style={inputStyle} />
                        </div>
                      </div>
                    </div>

                    <div style={{ border: `2px solid ${color.ink}`, background: color.white, padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <span style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, textTransform: "uppercase", color: color.ink }}>
                          IMAP (Reply &amp; Bounce Detection)
                        </span>
                        <label style={{ display: "flex", alignItems: "center", gap: 6, fontFamily: font.body, fontSize: 11.5, cursor: "pointer" }}>
                          <input type="checkbox" checked={sameImapCreds} onChange={(e) => setSameImapCreds(e.target.checked)} />
                          Same login as SMTP
                        </label>
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr 1fr", gap: 8 }}>
                        <div>
                          <label style={labelStyle}>IMAP Host</label>
                          <input value={emailForm.imapHost ?? ""} onChange={(e) => setEmailForm({ ...emailForm, imapHost: e.target.value })} placeholder="imap.domain.com" style={inputStyle} />
                        </div>
                        <div>
                          <label style={labelStyle}>Port</label>
                          <input type="number" value={emailForm.imapPort ?? 993} onChange={(e) => setEmailForm({ ...emailForm, imapPort: Number(e.target.value) })} style={inputStyle} />
                        </div>
                        <div>
                          <label style={labelStyle}>Security</label>
                          <select value={emailForm.imapSecurity ?? "ssl"} onChange={(e) => setEmailForm({ ...emailForm, imapSecurity: e.target.value as "ssl" | "starttls" | "none" })} style={inputStyle}>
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
                            <input value={emailForm.imapUsername ?? ""} onChange={(e) => setEmailForm({ ...emailForm, imapUsername: e.target.value })} style={inputStyle} />
                          </div>
                          <div>
                            <label style={labelStyle}>IMAP Password</label>
                            <input type="password" value={emailForm.imapPassword ?? ""} onChange={(e) => setEmailForm({ ...emailForm, imapPassword: e.target.value })} style={inputStyle} />
                          </div>
                        </div>
                      )}
                    </div>
                  </>
                )}

                <div style={{ border: `2px solid ${color.ink}`, background: color.sand, padding: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                  <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, fontWeight: 700, cursor: "pointer" }}>
                    <input type="checkbox" checked={Boolean(emailForm.warmupEnabled)} onChange={(e) => setEmailForm({ ...emailForm, warmupEnabled: e.target.checked })} />
                    Enable warmup ramp-up &amp; bounce circuit breaker
                  </label>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8 }}>
                    <div>
                      <label style={labelStyle}>Start Cap/Day</label>
                      <input type="number" min={1} max={500} value={emailForm.warmupStartLimit ?? 10} onChange={(e) => setEmailForm({ ...emailForm, warmupStartLimit: Number(e.target.value) })} style={inputStyle} />
                    </div>
                    <div>
                      <label style={labelStyle}>+Per Day</label>
                      <input type="number" min={0} max={100} value={emailForm.warmupDailyIncrement ?? 5} onChange={(e) => setEmailForm({ ...emailForm, warmupDailyIncrement: Number(e.target.value) })} style={inputStyle} />
                    </div>
                    <div>
                      <label style={labelStyle}>Bounce Pause %</label>
                      <input type="number" min={0} max={100} value={emailForm.bouncePauseThresholdPct ?? 5} onChange={(e) => setEmailForm({ ...emailForm, bouncePauseThresholdPct: Number(e.target.value) })} style={inputStyle} />
                    </div>
                  </div>
                </div>

                <div>
                  <label style={labelStyle}>Plain-Text Signature</label>
                  <textarea rows={2} value={emailForm.signatureText ?? ""} onChange={(e) => setEmailForm({ ...emailForm, signatureText: e.target.value })} placeholder={"Best,\nAlex Rivera"} style={{ ...inputStyle, resize: "vertical" }} />
                </div>

                {!editingEmail && (
                  <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 12.5, cursor: "pointer" }}>
                    <input type="checkbox" checked={emailForm.verifyOnSave ?? true} onChange={(e) => setEmailForm({ ...emailForm, verifyOnSave: e.target.checked })} />
                    Verify SMTP &amp; IMAP login before saving
                  </label>
                )}

                <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                  <NeoButton variant="secondary" onClick={() => setModalOpen(false)}>Cancel</NeoButton>
                  <NeoButton type="submit" loading={saveEmailMutation.isPending}>
                    <CheckCircleIcon sx={{ fontSize: 16, mr: 0.5 }} />
                    {editingEmail ? "Save Changes" : "Connect Account"}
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
          className="neo-scrim-enter"
          onClick={() => setTestSendTarget(null)}
          style={{ position: "fixed", inset: 0, background: scrim, zIndex: 1300, display: "grid", placeItems: "center", padding: 16 }}
        >
          <div
            className="neo-modal-enter"
            onClick={(e) => e.stopPropagation()}
            style={{ width: "min(440px, 100%)", background: color.bg, border: `3px solid ${color.ink}`, boxShadow: shadow.md, padding: 20, display: "flex", flexDirection: "column", gap: 12 }}
          >
            <h3 style={{ margin: 0, fontFamily: font.head, fontSize: 18, color: color.ink }}>SEND TEST EMAIL</h3>
            <div style={{ fontFamily: font.body, fontSize: 12.5, color: color.ink60 }}>
              From: <strong>{testSendTarget.emailAddress}</strong>
            </div>
            <div>
              <label style={labelStyle}>Recipient Email</label>
              <input type="email" value={testSendTo} onChange={(e) => setTestSendTo(e.target.value)} placeholder="you@example.com" style={inputStyle} />
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <NeoButton size="sm" variant="secondary" onClick={() => setTestSendTarget(null)}>Cancel</NeoButton>
              <NeoButton size="sm" loading={testSendMutation.isPending} disabled={!testSendTo.trim()} onClick={() => testSendMutation.mutate()}>
                Send Test
              </NeoButton>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
