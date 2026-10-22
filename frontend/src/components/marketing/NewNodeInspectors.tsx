// Inspector panels for the 5 automation nodes:
// schedule_trigger, send_whatsapp, social_dm, sheets_append, lead_score_op

import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import AddIcon from "@mui/icons-material/Add";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import { marketingApi } from "../../api/marketing";
import type { AutomationNodeData, LeadSet, NodeRuntimeTelemetry } from "../../types";
import { color, font, textColor } from "../../theme/neobrutalist";
import InlineWarning from "../neo/InlineWarning";
import NeoButton from "../neo/NeoButton";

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

const CRON_PRESETS = [
  { label: "Every Monday 9am", cron: "0 9 * * 1" },
  { label: "Daily 8am", cron: "0 8 * * *" },
  { label: "Weekdays 9am", cron: "0 9 * * 1-5" },
  { label: "Every 6 hours", cron: "0 */6 * * *" },
];

const COMMON_TIMEZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Toronto",
  "Europe/London",
  "Europe/Paris",
  "Europe/Berlin",
  "Asia/Karachi",
  "Asia/Dubai",
  "Asia/Singapore",
  "Asia/Tokyo",
  "Australia/Sydney",
];

export function ScheduleTriggerInspector({
  automationId,
  nodeId,
  isPreview,
  runtime,
  data,
  leadSets,
  patch,
}: {
  automationId: string;
  nodeId?: string;
  isPreview?: boolean;
  runtime?: NodeRuntimeTelemetry;
  data: AutomationNodeData;
  leadSets: LeadSet[];
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const [runMsg, setRunMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const triggerNow = useMutation({
    mutationFn: () => marketingApi.triggerScheduleNow(automationId, nodeId),
    onSuccess: (res) =>
      setRunMsg({ kind: "ok", text: `Enrolled ${res.enrolled} matching lead(s)` }),
    onError: (err) =>
      setRunMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Trigger failed",
      }),
  });

  const cronExpr = String(data.cronExpression ?? "0 9 * * 1").trim();
  const cronFieldCount = cronExpr ? cronExpr.split(/\s+/).length : 0;
  const cronError = !cronExpr
    ? "Cron expression is required."
    : cronFieldCount !== 5
      ? `Expected 5 space-separated fields (got ${cronFieldCount}).`
      : null;

  const filterRule = String(data.filterRule || "all");
  const filterValue = String(data.filterValue ?? "").trim();
  const requiredValRules = ["has_tag", "not_has_tag", "status_equals"];
  const numericRules = ["score_lte", "score_gte"];
  const needsFilterVal = requiredValRules.includes(filterRule) || numericRules.includes(filterRule);
  const filterError =
    requiredValRules.includes(filterRule) && !filterValue
      ? `Filter rule '${filterRule}' requires a value.`
      : numericRules.includes(filterRule) && filterValue && !Number.isFinite(Number(filterValue))
        ? "Score threshold must be a valid number."
        : null;

  const formatTs = (iso?: string | null) => {
    if (!iso) return "—";
    const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {runtime && (
        <div
          style={{
            border: `2px solid ${color.ink}`,
            background: color.white,
            padding: "8px 9px",
            display: "flex",
            flexDirection: "column",
            gap: 4,
            fontFamily: font.mono,
            fontSize: 11,
          }}
        >
          <div>
            Next run: <strong>{formatTs(runtime.nextRunAt)}</strong>
          </div>
          <div>
            Last run: <strong>{formatTs(runtime.lastRunAt)}</strong>
            {runtime.lastRunAt ? ` (${runtime.lastEnrolledCount ?? 0} enrolled)` : ""}
          </div>
          {runtime.lastError && (
            <div style={{ color: color.pink, fontWeight: 700, wordBreak: "break-word" }}>
              Error: {runtime.lastError}
            </div>
          )}
        </div>
      )}

      <div>
        <label style={labelStyle}>Cron Expression (5-field) *</label>
        <input
          value={String(data.cronExpression ?? "0 9 * * 1")}
          onChange={(e) => patch({ cronExpression: e.target.value })}
          placeholder="0 9 * * 1"
          style={{ ...inputStyle, fontFamily: font.mono }}
        />
        {cronError && <InlineWarning>{cronError}</InlineWarning>}
        <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 6 }}>
          {CRON_PRESETS.map((p) => (
            <button
              key={p.cron}
              type="button"
              onClick={() => patch({ cronExpression: p.cron })}
              style={{
                border: `1.5px solid ${color.ink}`,
                background: data.cronExpression === p.cron ? color.yellow : color.white,
                color: data.cronExpression === p.cron ? color.onAccent : color.ink,
                minHeight: 28,
                padding: "3px 8px",
                fontFamily: font.mono,
                fontSize: 11,
                cursor: "pointer",
              }}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      <div>
        <label style={labelStyle}>Timezone (IANA)</label>
        <input
          list="schedule-trigger-timezones"
          value={String(data.timezone ?? "")}
          onChange={(e) => patch({ timezone: e.target.value })}
          placeholder="Blank = automation timezone (UTC)"
          style={inputStyle}
        />
        <datalist id="schedule-trigger-timezones">
          {COMMON_TIMEZONES.map((tz) => (
            <option key={tz} value={tz} />
          ))}
        </datalist>
      </div>

      <div>
        <label style={labelStyle}>Lead Set (Optional Override)</label>
        <select
          value={String(data.leadSetId ?? "")}
          onChange={(e) => patch({ leadSetId: e.target.value })}
          style={inputStyle}
        >
          <option value="">Use automation default Lead Set</option>
          {leadSets.map((ls) => (
            <option key={ls.id} value={ls.id}>
              {ls.name} ({ls.leadsCount} leads)
            </option>
          ))}
        </select>
      </div>

      <div>
        <label style={labelStyle}>Batch Filter Rule</label>
        <select
          value={filterRule}
          onChange={(e) => {
            const nextRule = e.target.value;
            if (nextRule === "status_equals" && !["open", "claimed", "closed"].includes(filterValue.toLowerCase())) {
              patch({ filterRule: nextRule, filterValue: "open" });
            } else {
              patch({ filterRule: nextRule });
            }
          }}
          style={inputStyle}
        >
          <option value="all">All leads in Lead Set</option>
          <option value="missing_ssl">Missing SSL / HTTP-only websites</option>
          <option value="missing_email">Missing email address</option>
          <option value="missing_phone">Missing phone / mobile</option>
          <option value="is_unclaimed">Unclaimed Google listing</option>
          <option value="has_whatsapp">Has WhatsApp link</option>
          <option value="has_tag">Has tag…</option>
          <option value="not_has_tag">Does NOT have tag…</option>
          <option value="status_equals">Status equals…</option>
          <option value="score_lte">Lead score ≤ …</option>
          <option value="score_gte">Lead score ≥ …</option>
        </select>
      </div>

      {needsFilterVal && (
        <div>
          <label style={labelStyle}>Filter Value</label>
          {filterRule === "status_equals" ? (
            <select
              value={String(data.filterValue ?? "open")}
              onChange={(e) => patch({ filterValue: e.target.value })}
              style={inputStyle}
            >
              <option value="open">open</option>
              <option value="claimed">claimed</option>
              <option value="closed">closed</option>
            </select>
          ) : (
            <input
              value={String(data.filterValue ?? "")}
              onChange={(e) => patch({ filterValue: e.target.value })}
              placeholder={filterRule.includes("score") ? "50" : "no-ssl"}
              style={inputStyle}
            />
          )}
          {filterError && <InlineWarning>{filterError}</InlineWarning>}
        </div>
      )}

      <div>
        <label style={labelStyle}>Max Leads Per Firing</label>
        <input
          type="number"
          min={1}
          max={10000}
          value={Number(data.batchLimit ?? 500)}
          onChange={(e) => {
            const v = Math.round(Number(e.target.value));
            patch({
              batchLimit: Number.isFinite(v) ? Math.max(1, Math.min(10000, v)) : 500,
            });
          }}
          style={inputStyle}
        />
      </div>

      <label style={checkRowStyle}>
        <input
          type="checkbox"
          checked={data.allowReenroll !== false}
          onChange={(e) => patch({ allowReenroll: e.target.checked })}
        />
        <span>Allow re-enrolling leads on each new cron cycle</span>
      </label>

      <label style={checkRowStyle}>
        <input
          type="checkbox"
          checked={Boolean(data.runOnActivate)}
          onChange={(e) => patch({ runOnActivate: e.target.checked })}
        />
        <span>Run immediately when first activated</span>
      </label>

      <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60, lineHeight: 1.4 }}>
        Leads already active in this automation or suppressed are always skipped. Unknown filter
        rules fail closed (enroll nothing).
      </div>

      {!isPreview && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 4 }}>
          <NeoButton
            variant="primary"
            size="sm"
            disabled={triggerNow.isPending || Boolean(cronError)}
            onClick={() => {
              setRunMsg(null);
              triggerNow.mutate();
            }}
          >
            <PlayArrowIcon sx={{ fontSize: 15, mr: 0.4 }} />
            {triggerNow.isPending ? "Running…" : "Run Schedule Now"}
          </NeoButton>
          {runMsg && (
            <div
              style={{
                fontFamily: font.mono,
                fontSize: 11,
                fontWeight: 700,
                color: runMsg.kind === "ok" ? textColor.green : color.pink,
              }}
            >
              {runMsg.text}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function SendWhatsAppInspector({
  data,
  patch,
}: {
  data: AutomationNodeData;
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const mode = String(data.messageMode || "text");
  const provider = String(data.provider || "auto");
  const bodyText = String(data.bodyText ?? "");
  const charLimit = provider === "meta" ? 4096 : 1600;
  const tplVal = String(data.templateName ?? data.contentSid ?? "").trim();
  const tplLang = String(data.templateLang ?? "en_US").trim();
  const langInvalid =
    mode === "template" &&
    provider !== "twilio" &&
    !/^[A-Za-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})?$/.test(tplLang);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div>
        <label style={labelStyle}>Provider</label>
        <select
          value={provider}
          onChange={(e) => patch({ provider: e.target.value })}
          style={inputStyle}
        >
          <option value="auto">Auto (Meta Cloud → Twilio)</option>
          <option value="meta">Meta WhatsApp Cloud API</option>
          <option value="twilio">Twilio WhatsApp</option>
        </select>
      </div>

      <div>
        <label style={labelStyle}>Message Mode</label>
        <select
          value={mode}
          onChange={(e) => patch({ messageMode: e.target.value as "text" | "template" })}
          style={inputStyle}
        >
          <option value="text">Free-form Text (24h window / Twilio)</option>
          <option value="template">Approved Template (Business-initiated)</option>
        </select>
      </div>

      {mode === "template" ? (
        <>
          <div>
            <label style={labelStyle}>
              {provider === "twilio" ? "Twilio Content SID *" : "Template Name *"}
            </label>
            <input
              value={String(data.templateName ?? data.contentSid ?? "")}
              onChange={(e) =>
                patch(
                  provider === "twilio"
                    ? { contentSid: e.target.value, templateName: e.target.value }
                    : { templateName: e.target.value },
                )
              }
              placeholder={provider === "twilio" ? "HXxxxxxxxx..." : "hello_world"}
              style={{ ...inputStyle, fontFamily: font.mono }}
            />
            {!tplVal && (
              <InlineWarning>
                {provider === "twilio" ? "Twilio Content SID" : "Template name"} is required in
                template mode.
              </InlineWarning>
            )}
          </div>
          {provider !== "twilio" && (
            <div>
              <label style={labelStyle}>Language Code</label>
              <input
                value={String(data.templateLang ?? "en_US")}
                onChange={(e) => patch({ templateLang: e.target.value })}
                placeholder="en_US"
                style={{ ...inputStyle, fontFamily: font.mono }}
              />
              {langInvalid && (
                <InlineWarning>Use a valid language code like en_US or es_ES.</InlineWarning>
              )}
            </div>
          )}
          <div>
            <label style={labelStyle}>Template Params (comma-separated, tokens ok)</label>
            <input
              value={String(data.templateParams ?? "")}
              onChange={(e) => patch({ templateParams: e.target.value })}
              placeholder="{{first_name}}, {{name}}"
              style={inputStyle}
            />
            <div style={{ marginTop: 4, fontSize: 11, fontFamily: font.body, color: color.ink60 }}>
              Each comma-separated slot renders tokens individually so commas inside company names
              do not split a parameter.
            </div>
          </div>
        </>
      ) : (
        <div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
            <label style={{ ...labelStyle, marginBottom: 0 }}>Message Body *</label>
            <span
              style={{
                fontFamily: font.mono,
                fontSize: 11,
                fontWeight: 700,
                color: bodyText.length > charLimit ? color.pink : color.ink60,
              }}
            >
              {bodyText.length}/{charLimit}
            </span>
          </div>
          <textarea
            rows={4}
            value={bodyText}
            onChange={(e) => patch({ bodyText: e.target.value })}
            placeholder="Hi {{first_name}}, saw {{name}} on Google Maps..."
            style={{ ...inputStyle, resize: "vertical" }}
          />
          {!bodyText.trim() && (
            <InlineWarning>Message body cannot be empty in text mode.</InlineWarning>
          )}
          {bodyText.length > charLimit && (
            <InlineWarning>
              Body exceeds the {charLimit}-character limit and will be truncated on send.
            </InlineWarning>
          )}
        </div>
      )}

      <label style={checkRowStyle}>
        <input
          type="checkbox"
          checked={data.fallbackMobile !== false}
          onChange={(e) => patch({ fallbackMobile: e.target.checked })}
        />
        <span>Fallback to direct mobile phone if no WhatsApp link</span>
      </label>
      <label style={checkRowStyle}>
        <input
          type="checkbox"
          checked={data.fallbackPhone !== false}
          onChange={(e) => patch({ fallbackPhone: e.target.checked })}
        />
        <span>Fallback to main listing phone if mobile missing</span>
      </label>

      <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60, lineHeight: 1.45 }}>
        Configure Meta Cloud / Twilio keys &amp; inbound webhook URLs in{" "}
        <Link to="/automations/settings">Keys &amp; Alerts</Link>. Replies &amp; <code>STOP</code>{" "}
        opt-outs land in the <Link to="/automations/inbox">Unified Inbox</Link>.
      </div>
    </div>
  );
}

export function SocialDmInspector({
  data,
  patch,
}: {
  data: AutomationNodeData;
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const mode = String(data.dmMode || "api_with_task_fallback");
  const platform = String(data.platform || "auto");
  const provider = String(data.provider || "auto");
  const messageText = String(data.messageText ?? "");
  const isHeyreachMismatch =
    mode !== "task" &&
    provider === "heyreach" &&
    ["instagram", "facebook", "twitter"].includes(platform);
  const charLimit = mode !== "task" ? (provider === "heyreach" ? 1500 : 2000) : null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div>
        <label style={labelStyle}>Execution Mode</label>
        <select
          value={mode}
          onChange={(e) => patch({ dmMode: e.target.value as AutomationNodeData["dmMode"] })}
          style={inputStyle}
        >
          <option value="api_with_task_fallback">API Send + Fallback to Manual Task</option>
          <option value="task">Manual Follow-Up Task Only</option>
          <option value="api">API Send Only (Unipile / HeyReach)</option>
        </select>
      </div>

      <div>
        <label style={labelStyle}>Social Platform</label>
        <select
          value={platform}
          onChange={(e) => patch({ platform: e.target.value as AutomationNodeData["platform"] })}
          style={inputStyle}
        >
          <option value="auto">Auto (LinkedIn → IG → FB → X)</option>
          <option value="linkedin">LinkedIn</option>
          <option value="instagram">Instagram</option>
          <option value="facebook">Facebook</option>
          <option value="twitter">X / Twitter</option>
        </select>
      </div>

      {mode !== "task" && (
        <>
          <div>
            <label style={labelStyle}>DM API Provider</label>
            <select
              value={provider}
              onChange={(e) => patch({ provider: e.target.value })}
              style={inputStyle}
            >
              <option value="auto">Auto (configured provider)</option>
              <option value="unipile">Unipile (LI / IG / FB)</option>
              <option value="heyreach">HeyReach (LinkedIn campaign)</option>
            </select>
            {isHeyreachMismatch && (
              <InlineWarning>
                HeyReach only supports LinkedIn — switch platform to LinkedIn or provider to Unipile.
              </InlineWarning>
            )}
          </div>
          {(provider === "heyreach" ||
            (provider === "auto" && (platform === "auto" || platform === "linkedin"))) && (
            <div>
              <label style={labelStyle}>HeyReach Campaign ID (optional override)</label>
              <input
                value={String(data.heyreachCampaignId ?? "")}
                onChange={(e) => patch({ heyreachCampaignId: e.target.value })}
                placeholder="Uses default from Keys & Alerts"
                style={{ ...inputStyle, fontFamily: font.mono }}
              />
            </div>
          )}
        </>
      )}

      {mode !== "api" && (
        <div>
          <label style={labelStyle}>Task Title</label>
          <input
            value={String(data.taskTitle ?? "")}
            onChange={(e) => patch({ taskTitle: e.target.value })}
            placeholder="DM {{name}} on social"
            style={inputStyle}
          />
        </div>
      )}

      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <label style={{ ...labelStyle, marginBottom: 0 }}>DM / Script Message *</label>
          {charLimit !== null && (
            <span
              style={{
                fontFamily: font.mono,
                fontSize: 11,
                fontWeight: 700,
                color: messageText.length > charLimit ? color.pink : color.ink60,
              }}
            >
              {messageText.length}/{charLimit}
            </span>
          )}
        </div>
        <textarea
          rows={4}
          value={messageText}
          onChange={(e) => patch({ messageText: e.target.value })}
          placeholder="Hey {{first_name}}! Loved what {{name}} is doing in {{city}}..."
          style={{ ...inputStyle, resize: "vertical" }}
        />
        {!messageText.trim() && (
          <InlineWarning>DM / follow-up message script cannot be empty.</InlineWarning>
        )}
        {charLimit !== null && messageText.length > charLimit && (
          <InlineWarning>
            Message exceeds the {charLimit}-character API limit and will be truncated on send.
          </InlineWarning>
        )}
      </div>

      {mode !== "api" && (
        <div>
          <label style={labelStyle}>Task Due In (days)</label>
          <input
            type="number"
            min={0}
            max={365}
            value={data.dueInDays ?? 1}
            onChange={(e) => {
              const v = Math.round(Number(e.target.value));
              patch({ dueInDays: Number.isFinite(v) ? Math.max(0, Math.min(365, v)) : 1 });
            }}
            style={inputStyle}
          />
        </div>
      )}

      {mode !== "task" && (
        <label style={checkRowStyle}>
          <input
            type="checkbox"
            checked={data.skipIfNoProfileUrl !== false}
            onChange={(e) => patch({ skipIfNoProfileUrl: e.target.checked })}
          />
          <span>Skip API send if lead has no matching profile URL</span>
        </label>
      )}

      <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60, lineHeight: 1.45 }}>
        View &amp; complete manual tasks in <Link to="/automations/tasks">Follow-Up Tasks</Link>.
        API keys live in <Link to="/automations/settings">Keys &amp; Alerts</Link>.
      </div>
    </div>
  );
}

const DEFAULT_SHEET_COLS: { header: string; value: string }[] = [
  { header: "name", value: "{{name}}" },
  { header: "email", value: "{{email}}" },
  { header: "phone", value: "{{phone}}" },
  { header: "website", value: "{{website}}" },
  { header: "city", value: "{{city}}" },
  { header: "score", value: "{{score}}" },
  { header: "tags", value: "{{tags}}" },
  { header: "place_key", value: "{{place_key}}" },
];

export function SheetsAppendInspector({
  data,
  patch,
}: {
  data: AutomationNodeData;
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const provider = String(data.provider || "google_sheets");
  const rows: { header: string; value: string }[] =
    Array.isArray(data.columnMapping) && data.columnMapping.length > 0
      ? data.columnMapping
      : DEFAULT_SHEET_COLS;

  const updateRow = (idx: number, field: "header" | "value", val: string) => {
    const next = rows.map((r, i) => (i === idx ? { ...r, [field]: val } : r));
    patch({ columnMapping: next });
  };

  const sheetRaw = String(data.spreadsheetId ?? "").trim();
  const sheetValid =
    /\/spreadsheets\/d\/[a-zA-Z0-9-_]+/.test(sheetRaw) || /^[a-zA-Z0-9-_]{15,}$/.test(sheetRaw);
  const baseRaw = String(data.airtableBaseId ?? "").trim();
  const tableRaw = String(data.airtableTableName ?? "").trim();
  const dedupeField = String(data.dedupeByField || "none").trim().toLowerCase();
  const hdrsLow = rows.map((r) => String(r.header || "").trim().toLowerCase()).filter(Boolean);
  const dupHeaders = Array.from(
    new Set(hdrsLow.filter((h, i) => hdrsLow.indexOf(h) !== i))
  );
  const missingDedupeCol = dedupeField !== "none" && !hdrsLow.includes(dedupeField);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div>
        <label style={labelStyle}>Destination</label>
        <select
          value={provider}
          onChange={(e) => patch({ provider: e.target.value })}
          style={inputStyle}
        >
          <option value="google_sheets">Google Sheets (Service Account)</option>
          <option value="airtable">Airtable (Personal Access Token)</option>
        </select>
      </div>

      {provider === "airtable" ? (
        <>
          <div>
            <label style={labelStyle}>Airtable Base ID *</label>
            <input
              value={String(data.airtableBaseId ?? "")}
              onChange={(e) => patch({ airtableBaseId: e.target.value })}
              placeholder="appXXXXXXXXXXXXXX"
              style={{ ...inputStyle, fontFamily: font.mono }}
            />
            {(!baseRaw || baseRaw.includes("/") || baseRaw.includes(" ")) && (
              <InlineWarning>Enter a valid Airtable Base ID (e.g. appXXXXXXXXXXXXXX).</InlineWarning>
            )}
          </div>
          <div>
            <label style={labelStyle}>Airtable Table Name *</label>
            <input
              value={String(data.airtableTableName ?? "")}
              onChange={(e) => patch({ airtableTableName: e.target.value })}
              placeholder="Leads"
              style={inputStyle}
            />
            {!tableRaw && <InlineWarning>Airtable Table Name is required.</InlineWarning>}
          </div>
        </>
      ) : (
        <>
          <div>
            <label style={labelStyle}>Spreadsheet ID or Full URL *</label>
            <input
              value={String(data.spreadsheetId ?? "")}
              onChange={(e) => patch({ spreadsheetId: e.target.value })}
              placeholder="https://docs.google.com/spreadsheets/d/..."
              style={{ ...inputStyle, fontFamily: font.mono }}
            />
            {!sheetValid && (
              <InlineWarning>Enter a valid Google Spreadsheet ID or full URL.</InlineWarning>
            )}
          </div>
          <div>
            <label style={labelStyle}>Sheet Tab Name</label>
            <input
              value={String(data.sheetTab ?? "Sheet1")}
              onChange={(e) => patch({ sheetTab: e.target.value })}
              placeholder="Sheet1"
              style={inputStyle}
            />
          </div>
          <label style={checkRowStyle}>
            <input
              type="checkbox"
              checked={data.createHeadersIfEmpty !== false}
              onChange={(e) => patch({ createHeadersIfEmpty: e.target.checked })}
            />
            <span>Auto-create header row if sheet is empty</span>
          </label>
        </>
      )}

      <div>
        <label style={labelStyle}>Deduplicate By Column</label>
        <select
          value={String(data.dedupeByField || "none")}
          onChange={(e) => patch({ dedupeByField: e.target.value })}
          style={inputStyle}
        >
          <option value="none">Always append new row</option>
          <option value="place_key">place_key</option>
          <option value="email">email</option>
          <option value="phone">phone</option>
          <option value="website">website</option>
        </select>
        {missingDedupeCol && (
          <InlineWarning>
            Column &quot;{dedupeField}&quot; is not in Column Mapping below — deduplication will be skipped.
          </InlineWarning>
        )}
      </div>

      {String(data.dedupeByField || "none") !== "none" && (
        <label style={checkRowStyle}>
          <input
            type="checkbox"
            checked={Boolean(data.updateOnDuplicate)}
            onChange={(e) => patch({ updateOnDuplicate: e.target.checked })}
          />
          <span>Update existing row instead of skipping duplicate</span>
        </label>
      )}

      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <label style={{ ...labelStyle, marginBottom: 0 }}>Column Mapping</label>
          <button
            type="button"
            onClick={() => patch({ columnMapping: [...rows, { header: "col", value: "{{name}}" }] })}
            style={{
              border: `1.5px solid ${color.ink}`,
              background: color.yellow,
              color: color.onAccent,
              minHeight: 28,
              padding: "2px 8px",
              display: "inline-flex",
              alignItems: "center",
              gap: 2,
              fontFamily: font.mono,
              fontSize: 11,
              cursor: "pointer",
            }}
          >
            <AddIcon sx={{ fontSize: 12 }} /> Add
          </button>
        </div>
        {dupHeaders.length > 0 && (
          <InlineWarning>Duplicate column header(s): {dupHeaders.join(", ")}.</InlineWarning>
        )}
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          {rows.map((r, idx) => (
            <div key={idx} style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input
                value={r.header}
                onChange={(e) => updateRow(idx, "header", e.target.value)}
                placeholder="Header"
                style={{ ...inputStyle, padding: "4px 6px", fontSize: 11, width: "40%", fontFamily: font.mono }}
              />
              <input
                value={r.value}
                onChange={(e) => updateRow(idx, "value", e.target.value)}
                placeholder="{{value}}"
                style={{ ...inputStyle, padding: "4px 6px", fontSize: 11, width: "52%", fontFamily: font.mono }}
              />
              <button
                type="button"
                aria-label="Remove column"
                onClick={() => patch({ columnMapping: rows.filter((_, i) => i !== idx) })}
                style={{
                  border: "none",
                  background: "transparent",
                  color: textColor.pink,
                  cursor: "pointer",
                  padding: 2,
                }}
              >
                <DeleteOutlineIcon sx={{ fontSize: 15 }} />
              </button>
            </div>
          ))}
        </div>
      </div>

      <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60, lineHeight: 1.45 }}>
        Credentials live in <Link to="/automations/settings">Keys &amp; Alerts</Link>. For Google
        Sheets, values are written as RAW text (preserves +phone numbers and blocks formula
        injection); share the sheet with your Service Account email as Editor.
      </div>
    </div>
  );
}

export function LeadScoreOpInspector({
  data,
  patch,
}: {
  data: AutomationNodeData;
  patch: (p: Partial<AutomationNodeData>) => void;
}) {
  const op = String(data.operation || "add");
  const needsPts = ["add", "subtract", "set_delta"].includes(op);
  const isDeltaRange = op === "set_delta";
  const rawPts = Number(data.points ?? 10);
  const pts = Number.isFinite(rawPts) ? Math.round(rawPts) : 0;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div>
        <label style={labelStyle}>Score Operation</label>
        <select
          value={op}
          onChange={(e) => {
            const nextOp = e.target.value as AutomationNodeData["operation"];
            if ((nextOp === "add" || nextOp === "subtract") && pts < 0) {
              patch({ operation: nextOp, points: Math.abs(pts) });
            } else {
              patch({ operation: nextOp });
            }
          }}
          style={inputStyle}
        >
          <option value="add">Add points (+delta)</option>
          <option value="subtract">Subtract points (-delta)</option>
          <option value="set_delta">Set cumulative delta</option>
          <option value="reset_delta">Reset adjustments to 0</option>
          <option value="recalculate">Recalculate base + delta</option>
        </select>
      </div>

      {needsPts && (
        <div>
          <label style={labelStyle}>
            {isDeltaRange ? "Delta Value (-100 to 100)" : "Points (0 to 100)"}
          </label>
          <input
            type="number"
            min={isDeltaRange ? -100 : 0}
            max={100}
            value={isDeltaRange ? pts : Math.abs(pts)}
            onChange={(e) => {
              const v = Math.round(Number(e.target.value));
              if (!Number.isFinite(v)) {
                patch({ points: 0 });
                return;
              }
              patch({
                points: isDeltaRange
                  ? Math.max(-100, Math.min(100, v))
                  : Math.max(0, Math.min(100, Math.abs(v))),
              });
            }}
            style={inputStyle}
          />
          {!isDeltaRange && Math.abs(pts) === 0 && (
            <InlineWarning>0-point adjustment will be skipped as a no-op.</InlineWarning>
          )}
        </div>
      )}

      {op !== "recalculate" && op !== "reset_delta" && (
        <div>
          <label style={labelStyle}>Reason Label (shown in Lead Detail &amp; Exports)</label>
          <input
            maxLength={120}
            value={String(data.reason ?? "")}
            onChange={(e) => patch({ reason: e.target.value })}
            placeholder="e.g. verified personal email"
            style={inputStyle}
          />
        </div>
      )}

      {(op === "add" || op === "subtract") && (
        <label style={checkRowStyle}>
          <input
            type="checkbox"
            checked={data.dedupePerNode !== false}
            onChange={(e) => patch({ dedupePerNode: e.target.checked })}
          />
          <span>Apply at most once per lead for this node (safe for cron re-runs)</span>
        </label>
      )}

      <div style={{ fontSize: 11, fontFamily: font.body, color: color.ink60, lineHeight: 1.45 }}>
        Adjustments are persisted on the lead (<code>score_delta</code>) and combined with the base
        scoring formula (clamped 0–100) across Conditions, Lead Detail, and Exports.{" "}
        <code>set_delta</code> replaces prior adjustment reasons.
      </div>
    </div>
  );
}
