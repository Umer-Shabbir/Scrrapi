// Reusable inspector panel for facebook_scraper, instagram_scraper, and linkedin_scraper nodes.

import { Link } from "react-router-dom";
import type { AutomationNodeData, SocialAccount, SocialAccountPlatform } from "../../types";
import { color, font, textColor } from "../../theme/neobrutalist";
import InlineWarning from "../neo/InlineWarning";

const inputStyle: React.CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  border: `2.5px solid ${color.ink}`,
  background: color.white,
  padding: "7px 9px",
  fontFamily: font.body,
  fontSize: 12.5,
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

const checkRowStyle: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 7,
  fontFamily: font.body,
  fontSize: 12,
  cursor: "pointer",
};

const PLATFORM_LABELS: Record<SocialAccountPlatform, string> = {
  facebook: "Facebook",
  instagram: "Instagram",
  linkedin: "LinkedIn",
};

export default function SocialScraperInspector({
  platform,
  data,
  socialAccounts,
  patch,
}: {
  platform: SocialAccountPlatform;
  data: AutomationNodeData;
  socialAccounts: SocialAccount[];
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const platLabel = PLATFORM_LABELS[platform];
  const matching = socialAccounts.filter((a) => a.platform === platform);
  const selectedIds = Array.isArray(data.socialAccountIds)
    ? data.socialAccountIds.map(String)
    : data.accountId
      ? [String(data.accountId)]
      : [];

  const toggleAccount = (id: string) => {
    const next = selectedIds.includes(id)
      ? selectedIds.filter((x) => x !== id)
      : [...selectedIds, id];
    patch({ socialAccountIds: next });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div
        style={{
          border: `2px solid ${color.ink}`,
          background: color.sand,
          padding: "8px 10px",
          fontFamily: font.body,
          fontSize: 11.5,
          color: color.ink,
        }}
      >
        <strong>Top-tier leads only:</strong> Filter upstream (e.g. Condition{" "}
        <code>score_gte</code>) so only selected leads visit {platLabel} using your logged-in
        session. If {platLabel} shows a login wall or rate limit, this node halts immediately and
        flags the account.
      </div>

      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <label style={{ ...labelStyle, marginBottom: 0 }}>{platLabel} Account Pool *</label>
          <Link
            to="/automations/accounts"
            style={{ fontFamily: font.body, fontSize: 11, fontWeight: 700, color: textColor.blue }}
          >
            Manage Accounts →
          </Link>
        </div>

        {matching.length === 0 ? (
          <InlineWarning>
            <span style={{ fontSize: 11.5 }}>
              No {platLabel} account connected yet. Open{" "}
              <Link to="/automations/accounts" style={{ color: color.ink, fontWeight: 700 }}>
                Connected Accounts
              </Link>{" "}
              to sign in or import a session.
            </span>
          </InlineWarning>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {matching.map((acc) => {
              const checked = selectedIds.includes(acc.id);
              const badgeBg =
                acc.status === "connected"
                  ? color.green
                  : acc.status === "needs_reauth"
                    ? color.orange
                    : acc.status === "rate_limited"
                      ? color.yellow
                      : color.pink;
              return (
                <label
                  key={acc.id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    border: `2px solid ${color.ink}`,
                    background: checked ? color.yellow : color.white,
                    padding: "6px 8px",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 7, minWidth: 0 }}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleAccount(acc.id)}
                    />
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 12, color: color.ink, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {acc.label}
                      </div>
                      <div style={{ fontFamily: font.mono, fontSize: 10.5, color: color.ink60 }}>
                        {acc.scrapedTodayCount}/{acc.dailyScrapeLimit} today · {acc.minIntervalS}s gap
                      </div>
                    </div>
                  </div>
                  <span
                    style={{
                      border: `1.5px solid ${color.ink}`,
                      background: badgeBg,
                      padding: "1px 5px",
                      fontFamily: font.mono,
                      fontSize: 9.5,
                      fontWeight: 700,
                      textTransform: "uppercase",
                      flexShrink: 0,
                    }}
                  >
                    {acc.status === "connected" ? "OK" : acc.status.replace("_", " ")}
                  </span>
                </label>
              );
            })}
          </div>
        )}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
        <div>
          <label style={labelStyle}>Skip If Scraped (days)</label>
          <input
            type="number"
            min={0}
            max={365}
            value={Number(data.skipIfScrapedWithinDays ?? 30)}
            onChange={(e) => patch({ skipIfScrapedWithinDays: Number(e.target.value) })}
            style={inputStyle}
          />
        </div>
        <div>
          <label style={labelStyle}>On Session Wall</label>
          <select
            value={String(data.onSessionError ?? "pause_wait")}
            onChange={(e) => patch({ onSessionError: e.target.value as "pause_wait" | "skip" })}
            style={inputStyle}
          >
            <option value="pause_wait">Pause &amp; wait for re-login</option>
            <option value="skip">Skip &amp; continue flow</option>
          </select>
        </div>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 7 }}>
        <label style={checkRowStyle}>
          <input
            type="checkbox"
            checked={data.autoBackfillContacts !== false}
            onChange={(e) => patch({ autoBackfillContacts: e.target.checked })}
          />
          Backfill email, phone, website{platform === "linkedin" ? " & decision maker" : ""}
        </label>
        <label style={checkRowStyle}>
          <input
            type="checkbox"
            checked={Boolean(data.overwrite)}
            onChange={(e) => patch({ overwrite: e.target.checked })}
          />
          Overwrite existing core fields if already filled
        </label>
        <label style={checkRowStyle}>
          <input
            type="checkbox"
            checked={Boolean(data.extractPosts)}
            onChange={(e) => patch({ extractPosts: e.target.checked })}
          />
          Extract latest post date metadata
        </label>
      </div>
    </div>
  );
}
