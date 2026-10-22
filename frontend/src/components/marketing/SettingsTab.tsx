// Schedule & Settings tab inside the Automation Editor.

import type { LeadSet, SendWindow } from "../../types";
import { color, font, shadow } from "../../theme/neobrutalist";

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
  textTransform: "uppercase",
  letterSpacing: "0.4px",
  color: color.ink,
  marginBottom: 4,
};

const DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

interface SettingsTabProps {
  name: string;
  description: string;
  leadSetId: string | null;
  leadSets: LeadSet[];
  autoEnrollNewLeads: boolean;
  scheduleCron: string;
  timezone: string;
  sendWindow: SendWindow;
  stopOnReply: boolean;
  stopOnBounce: boolean;
  respectSuppression: boolean;
  verifyMxBeforeSend: boolean;
  includeUnsubscribeFooter: boolean;
  bouncePauseThresholdPct: number;
  onChange: (patch: {
    name?: string;
    description?: string;
    leadSetId?: string | null;
    autoEnrollNewLeads?: boolean;
    scheduleCron?: string;
    timezone?: string;
    sendWindow?: SendWindow;
    stopOnReply?: boolean;
    stopOnBounce?: boolean;
    respectSuppression?: boolean;
    verifyMxBeforeSend?: boolean;
    includeUnsubscribeFooter?: boolean;
    bouncePauseThresholdPct?: number;
  }) => void;
}

export default function SettingsTab({
  name,
  description,
  leadSetId,
  leadSets,
  autoEnrollNewLeads,
  scheduleCron,
  timezone,
  sendWindow,
  stopOnReply,
  stopOnBounce,
  respectSuppression,
  verifyMxBeforeSend,
  includeUnsubscribeFooter,
  bouncePauseThresholdPct,
  onChange,
}: SettingsTabProps) {
  const toggleDay = (dayIdx: number) => {
    const curr = new Set(sendWindow.days ?? [0, 1, 2, 3, 4]);
    if (curr.has(dayIdx)) curr.delete(dayIdx);
    else curr.add(dayIdx);
    onChange({ sendWindow: { ...sendWindow, days: Array.from(curr).sort() } });
  };

  return (
    <div style={{ padding: 24, overflowY: "auto", flex: 1 }}>
      <div style={{ maxWidth: 760, display: "flex", flexDirection: "column", gap: 18 }}>
        {/* General */}
        <div style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, padding: 18, display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ fontFamily: font.head, fontSize: 16 }}>GENERAL & LEAD SET</div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <div>
              <label style={labelStyle}>Automation Name</label>
              <input value={name} onChange={(e) => onChange({ name: e.target.value })} style={inputStyle} />
            </div>
            <div>
              <label style={labelStyle}>Assigned Lead Set</label>
              <select
                value={leadSetId ?? ""}
                onChange={(e) => onChange({ leadSetId: e.target.value || null })}
                style={inputStyle}
              >
                <option value="">Unassigned</option>
                {leadSets.map((ls) => (
                  <option key={ls.id} value={ls.id}>
                    {ls.name} ({ls.leadsCount} leads)
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div>
            <label style={labelStyle}>Description</label>
            <input
              value={description}
              onChange={(e) => onChange({ description: e.target.value })}
              style={inputStyle}
            />
          </div>
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={autoEnrollNewLeads}
              onChange={(e) => onChange({ autoEnrollNewLeads: e.target.checked })}
            />
            <strong>Continuous enrollment:</strong> automatically enroll newly added leads in this Lead Set
          </label>
        </div>

        {/* Schedule & Send Window */}
        <div style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, padding: 18, display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ fontFamily: font.head, fontSize: 16 }}>SCHEDULE & SEND WINDOW</div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <div>
              <label style={labelStyle}>Start / Sync Cron (Optional 5-field)</label>
              <input
                value={scheduleCron}
                onChange={(e) => onChange({ scheduleCron: e.target.value })}
                placeholder="e.g. 0 9 * * 1-5 (blank = continuous)"
                style={{ ...inputStyle, fontFamily: font.mono }}
              />
            </div>
            <div>
              <label style={labelStyle}>Timezone (IANA)</label>
              <input
                value={timezone}
                onChange={(e) => onChange({ timezone: e.target.value })}
                placeholder="UTC, America/Chicago, Asia/Karachi..."
                style={inputStyle}
              />
            </div>
          </div>

          <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer", marginTop: 4 }}>
            <input
              type="checkbox"
              checked={Boolean(sendWindow.enabled)}
              onChange={(e) => onChange({ sendWindow: { ...sendWindow, enabled: e.target.checked } })}
            />
            Only send emails inside this daily delivery window
          </label>

          {sendWindow.enabled && (
            <div style={{ border: `2px solid ${color.ink}`, background: color.sand, padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {DAY_LABELS.map((lbl, idx) => {
                  const active = (sendWindow.days ?? []).includes(idx);
                  return (
                    <button
                      key={lbl}
                      type="button"
                      onClick={() => toggleDay(idx)}
                      style={{
                        border: `2px solid ${color.ink}`,
                        background: active ? color.yellow : color.white,
                        color: active ? color.onAccent : color.ink,
                        minHeight: 32,
                        padding: "4px 10px",
                        fontFamily: font.body,
                        fontWeight: 700,
                        fontSize: 11,
                        cursor: "pointer",
                      }}
                    >
                      {lbl}
                    </button>
                  );
                })}
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                <div>
                  <label style={labelStyle}>Window Start</label>
                  <input
                    type="time"
                    value={sendWindow.startHour || "09:00"}
                    onChange={(e) => onChange({ sendWindow: { ...sendWindow, startHour: e.target.value } })}
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label style={labelStyle}>Window End</label>
                  <input
                    type="time"
                    value={sendWindow.endHour || "17:00"}
                    onChange={(e) => onChange({ sendWindow: { ...sendWindow, endHour: e.target.value } })}
                    style={inputStyle}
                  />
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Safety */}
        <div style={{ border: `3px solid ${color.ink}`, background: color.white, boxShadow: shadow.sm, padding: 18, display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ fontFamily: font.head, fontSize: 16 }}>EXECUTION RULES &amp; SAFEGUARDS</div>
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={respectSuppression}
              onChange={(e) => onChange({ respectSuppression: e.target.checked })}
            />
            Skip globally suppressed domains/emails and leads marked suppressed
          </label>
          <div style={{ borderTop: `2px solid ${color.rule}`, paddingTop: 10, marginTop: 4, display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ fontFamily: font.body, fontWeight: 700, fontSize: 11, letterSpacing: "0.4px", textTransform: "uppercase", color: color.ink60 }}>
              Email Outreach Nodes Only
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={stopOnReply}
                onChange={(e) => onChange({ stopOnReply: e.target.checked })}
              />
              Stop sequence automatically when a reply is detected (turn off to branch via Condition node)
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={stopOnBounce}
                onChange={(e) => onChange({ stopOnBounce: e.target.checked })}
              />
              Stop sequence automatically when an email bounces
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={verifyMxBeforeSend}
                onChange={(e) => onChange({ verifyMxBeforeSend: e.target.checked })}
              />
              Pre-send MX verification (skip invalid/dead email domains before sending)
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontFamily: font.body, fontSize: 13, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={includeUnsubscribeFooter}
                onChange={(e) => onChange({ includeUnsubscribeFooter: e.target.checked })}
              />
              Append one-click unsubscribe link &amp; RFC 8058 header automatically
            </label>
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 4 }}>
              <label style={{ ...labelStyle, marginBottom: 0 }}>Bounce Circuit Breaker (%):</label>
              <input
                type="number"
                min={0}
                max={100}
                value={bouncePauseThresholdPct}
                onChange={(e) => onChange({ bouncePauseThresholdPct: Number(e.target.value) })}
                style={{ ...inputStyle, width: 90, padding: "5px 8px" }}
              />
              <span style={{ fontFamily: font.mono, fontSize: 11, color: color.ink60 }}>
                Auto-pause after 10+ sends (0 = disabled)
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
