// Shared types, mirrored from backend Pydantic schemas (app/api/routers/*).

// "paused" and "cancelled" are only ever reached through the queue controls
// (POST /api/jobs/{id}/pause | cancel). No worker produces them, and a JobTarget
// is never "paused" — pausing is a property of the job, so an area that is
// already scraping either finishes or is cancelled with the rest.
export type JobStatus = "queued" | "running" | "paused" | "done" | "error" | "cancelled";

// Which queue controls the job will accept right now. Sent by the API rather
// than derived here so the button state and the endpoint that would 409 can't
// disagree (backend: app/workers/control.py::job_actions).
export interface JobActions {
  pause: boolean;
  resume: boolean;
  cancel: boolean;
  delete: boolean;
}

export interface Job {
  id: string;
  status: JobStatus;
  source: JobSource;
  /** Set on the New Job Wizard's review step; null for jobs created without one. */
  name: string | null;
  createdAt: string;
  actions: JobActions;
  /** Present only on list rows (GET /api/jobs) -- places-done/places-found, 0-100. */
  progressPct?: number;
  /** Present only on list rows (GET /api/jobs). */
  leadsCount?: number;
}

// GET /api/jobs/stats -- dashboard stat row. Proxy health and quota are absent
// on purpose: neither has a backing data source yet (jobs.py::get_stats).
export interface JobStats {
  jobsRunning: number;
  placesScrapedToday: number;
  /** null when no results have landed today yet (nothing to take a % of). */
  leadsWithEmailPct: number | null;
}

// GET /api/jobs/activity -- derived from Job.updated_at, not a real event log.
export interface ActivityEntry {
  jobId: string;
  jobName: string | null;
  kind: "started" | "finished" | "failed" | "cancelled" | "paused" | string;
  status: JobStatus;
  at: string;
}

// What the control endpoints answer with: the job's fresh payload plus a summary
// of what the call actually did, so the UI can say "paused, 3 areas finishing"
// rather than a bare "paused" and then look wrong when results keep arriving.
export interface JobControlResponse extends Job {
  paused?: { released: number; stillRunning: number };
  resumed?: { dispatched: number; status: JobStatus };
  cancelled?: { targetsCancelled: number; terminated: number };
}

export interface JobDeleteResponse {
  deleted: {
    jobId: string;
    wasLive: boolean;
    targets: number;
    results: number;
    exports: number;
    filesRemoved: number;
  };
}

// GET /api/jobs/{id} returns the same shape plus its targets (jobs.py::_job_dict).
export interface JobDetail extends Job {
  targets: JobTarget[];
}

export interface JobTarget {
  id: string;
  keyword: string;
  locationLabel: string;
  // The ZIP this target searches, plus what it was picked under. Null on a
  // hand-typed location, which has a label and nothing else.
  zipCode: string | null;
  city: string | null;
  region: string | null;
  country: string | null;
  status: JobStatus;
  // Two-phase: the feed scrape sets placesFound, then each place scrape counts
  // itself off in placesDone. The target is only done when they meet.
  placesFound: number;
  placesDone: number;
  // "queued" now means one of two things, and this is the difference: false is
  // waiting behind the concurrency limit, true is handed to a worker.
  dispatched: boolean;
}

export type JobSource = "google" | "bing";

export interface Result {
  id: string;
  /** Present on every Result row (backend: app/api/routers/jobs.py::_result_dict). */
  jobId: string;
  category: string | null;
  name: string | null;
  address: string | null;
  city: string | null;
  state: string | null;
  country: string | null;
  zipCode: string | null;
  /**
   * Both may hold several values joined with ", ": the Maps listing's own,
   * followed by whatever the deep site crawl found on the business's website.
   * Duplicates across the two sources are merged, so a number Maps and the site
   * both list appears once.
   */
  phone: string | null;
  email: string | null;
  /** Direct mobile / personal phone lines. */
  mobilePhone: string | null;
  /** Discovered decision maker (Owner, Founder, CEO names). */
  decisionMaker: string | null;
  website: string | null;
  latitude: number | null;
  longitude: number | null;
  // Social profiles, one column per network, filled by the deep site crawler
  // only — null on every row scraped with it switched off. `otherSocials` is the
  // joined tail (Pinterest, Telegram, Yelp …) that has no column of its own.
  facebook: string | null;
  instagram: string | null;
  linkedin: string | null;
  twitter: string | null;
  youtube: string | null;
  tiktok: string | null;
  whatsapp: string | null;
  otherSocials: string | null;
  socialEnrichmentJson?: Record<string, Record<string, unknown>> | null;
  scrapedAt: string;

  // Lead Detail only (backend: app/api/routers/jobs.py::_result_dict). Present
  // on every Result row, including the ones the paginated grid returns.
  status: LeadStatus;
  tags: string[];
  suppressed: boolean;
  /** From the place scraper's own listing data. Never set by anything else. */
  rating: number | null;
  /** Total review count from Google Maps listing. */
  reviewsCount: number | null;
  /** Sentiment analysis score (0.0 to 1.0). */
  sentimentScore: number | null;
  /** Sentiment label (Positive, Neutral, Mixed, Negative). */
  sentimentLabel: string | null;
  /** Extracted pain points / complaints summary from customer reviews. */
  painPoints: string | null;
  /** Whether the Google/Bing Maps listing has a "Claim this business" prompt. */
  isUnclaimed: boolean | null;
  /** Personalized AI outreach snippet generated from business/review context. */
  aiIcebreaker?: string | null;
  /** "maps listing" | "site crawl" | null -- which stage first supplied the value. */
  phoneSource: string | null;
  emailSource: string | null;
  /** From a one-off home-page fetch (backend: tech_fingerprint.py), not the deep crawler. */
  techStack: string[];
}

// Lead Detail's claimed/closed badge (Figma: Identity Block > Badge Row).
// "closed" has no UI action yet -- nothing sets it -- but the type allows for
// it rather than a bare open/claimed boolean, matching the backend column.
export type LeadStatus = "open" | "claimed" | "closed";

// Recomputed on every read from columns already on the row (phone/email/
// website/rating/tech stack/socials) -- never persisted, never fabricated.
export interface LeadScore {
  value: number;
  reasons: string[];
}

// One changed field on a re-scraped lead (backend/app/db/models/result.py::
// ResultHistory). Written only when a later job's result shares an earlier
// one's place_key and a tracked field (phone/email/rating) differs -- so this
// is empty for the common case of a lead scraped exactly once.
export interface ResultHistoryEntry {
  field: string;
  oldValue: string | null;
  newValue: string | null;
  changedAt: string;
}

// GET/PATCH /api/jobs/{jobId}/results/{resultId} -- same Result shape plus the
// two fields only the single-lead endpoint computes/queries.
export interface LeadDetail extends Result {
  history: ResultHistoryEntry[];
  score: LeadScore;
}

// Every list endpoint (jobs, results) answers with this envelope.
export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

export interface GeoOption {
  id: string;
  name: string;
  code?: string; // present on /api/geo/countries rows only
}

// GET /api/geo/zips answers with an envelope, not a bare list: a region-wide
// request can outrun the server's cap, and "select all" over a silently
// truncated list would queue fewer ZIPs than the user asked for.
export interface ZipOption extends GeoOption {
  cityName: string;
}

export interface ZipPage {
  items: ZipOption[];
  total: number;
  truncated: boolean;
}

// GET /api/geo/cities — same envelope, same reason: a large region holds tens
// of thousands of them, so the picker has to know it's seeing a capped slice.
export interface CityPage {
  items: GeoOption[];
  total: number;
  truncated: boolean;
  // False for the ~131 countries with no postal code system. There is no source
  // that can supply ZIPs for them, so the picker selects cities as the search
  // areas instead — see ZipCascadeSelect.
  regionHasZips: boolean;
}

// One queued search area — a ZIP, or a hand-typed label with nothing under it.
// Mirrors LocationSpec in backend/app/api/routers/jobs.py; sent as-is to
// POST /api/jobs and stored on the JobTarget it becomes.
export interface LocationTarget {
  /** Stable key for React lists and dedup: the geo zip id, or the label itself. */
  id: string;
  /** What gets appended to the keyword in the Maps query. */
  label: string;
  zipCode: string | null;
  city: string | null;
  region: string | null;
  country: string | null;
}

// Where the ZIP list is being drawn from in the cascade: one city, or every
// city in the selected state.
export type ZipScope = "city" | "region";

// Mirrors GET /api/auth/me.
export type TeamRole = "owner" | "operator" | "viewer";

export interface CurrentUser {
  id: string;
  email: string;
  role: TeamRole;
  /** NULL until the 3-pane compliance flow (Onboarding) is completed --
   * gates whether that modal shows on this load. */
  complianceAckAt: string | null;
}

// Mirrors GET /api/auth/license. Replaces the legacy title-bar
// "...7.8.2 [UNREGISTERED]..." check (MainForm.ValidateRegistration).
export interface License {
  plan: string | null;
  seats: number;
  expiresAt: string | null;
  active: boolean;
}

// Mirrors GET /api/auth/account (backend/app/api/routers/auth.py) — backs the
// Account & Billing screen. One fetch for signed-in info, license, quota, and
// usage history. Installation-wide (this app has no multi-tenancy), not
// scoped per-user, same as every other cross-cutting count elsewhere.
export interface AccountResponse {
  user: {
    id: string;
    email: string;
    role: string;
    /** Derived from `totp_secret IS NOT NULL` — no dedicated enrollment flow
     * exists yet, so this reports status, not a toggle. */
    twoFactorEnrolled: boolean;
  };
  apiVersion: string;
  license: License;
  quota: {
    placesThisMonth: number;
    /** Ceiling from a small plan→limit catalog (backend/app/core/plans.py) —
     * `License.plan` has no numeric ceiling of its own, unknown plans (incl.
     * "dev") fall back to a documented default rather than showing unlimited. */
    placesLimit: number;
    exportsThisMonth: number;
    exportsLimit: number;
    /** Start of next calendar month (UTC), ISO 8601. */
    resetsAt: string;
  };
  /**
   * Real per-month counts for whichever of the last 12 calendar months
   * actually have at least one scraped result — oldest first. Not padded to
   * a fixed 12 bars: a fresh install has no organic history before its own
   * first job, so months with zero results are simply absent rather than
   * shown as fabricated zero-bars.
   */
  usageHistory: { month: string; places: number }[];
}

// Mirrors POST /api/categories/upload (backend/app/api/routers/categories.py).
export interface CategoryUpload {
  keywords: string[];
  count: number;
  skipped: number;
  truncated: boolean;
}

// Email verification modes (Settings > Enrichment). "syntax_mx" adds a real
// DNS MX lookup (backend/app/scraping/common/email_verify.py) but isn't wired
// into the scrape pipeline yet -- see that module's docstring. Figma's third
// option ("+ SMTP") is deliberately not offered at all (real abuse-surface
// with no rate-limit story this cycle) rather than faked.
export type EmailVerificationMode = "off" | "syntax_mx";

// The six signals backend/app/scraping/common/lead_score.py computes.
// Figma's handoff lists more (review count, opening hours, claimed listing,
// contact form, permanently closed, chain/franchise match) that have no
// backing column on Result and nothing scrapes -- not offered as
// configurable weights for signals that don't exist.
// Keys match backend/app/core/runtime_settings.SCORE_WEIGHT_KEYS verbatim --
// this is a plain dict on the wire (not a pydantic model), so it is not
// camelCased like the rest of the response.
export interface ScoreWeights {
  email: number;
  website: number;
  phone: number;
  social: number;
  rating_high: number;
  rating_good: number;
  decision_maker: number;
  mobile_phone: number;
}

// Mirrors GET/PATCH /api/settings (backend/app/api/routers/settings.py).
// Installation-wide, not per-user — one worker fleet, one limit.
export interface AppSettings {
  /** How many areas may be scraped at the same time. */
  concurrentTargets: number;
  /** Ceiling the API will accept for the above. */
  maxConcurrentTargets: number;
  /** Areas in flight right now, across every job. */
  runningTargets: number;
  /** Areas queued but still behind the limit. */
  waitingTargets: number;
  /** Whether a result's website gets crawled for extra contact details. */
  deepCrawlEnabled: boolean;
  /** How many pages of one website a crawl may read. */
  deepCrawlMaxPages: number;
  /** Ceiling the API will accept for the above. */
  maxDeepCrawlPages: number;
  /** Per-host cooldown base (seconds). Takes effect on next worker restart —
   * see backend rate_limit.get_tracker's docstring. */
  cooldownBaseS: number;
  maxCooldownBaseS: number;
  /** Celery retry ceiling, applied uniformly across feed/place/export tasks. */
  retryCeiling: number;
  maxRetryCeiling: number;
  /** Whether a result's website gets an extra fetch to detect its platform/tooling. */
  techFingerprintEnabled: boolean;
  emailVerificationMode: EmailVerificationMode;
  emailVerificationModes: EmailVerificationMode[];
  scoreWeights: ScoreWeights;
  /** Days a result row is kept before the daily purge sweep removes it. */
  resultsRetentionDays: number;
  maxResultsRetentionDays: number;
  /** Days a generated export file is kept before the daily purge sweep removes it. */
  exportRetentionDays: number;
  maxExportRetentionDays: number;
  /** Whether waterfall third-party enrichment runs on missing/generic emails. */
  waterfallEnrichmentEnabled: boolean;
  waterfallProviders: string[];
  allWaterfallProviders: string[];
  hunterApiKey: string | null;
  prospeoApiKey: string | null;
  datagmaApiKey: string | null;
  findymailApiKey: string | null;
}

// Mirrors GET/POST /api/templates (backend/app/api/routers/templates.py).
export interface JobTemplate {
  id: string;
  name: string;
  source: JobSource;
  keywordCount: number;
  areaCount: number;
  targetCount: number;
  keywords: string[];
  locations: LocationTarget[];
  createdAt: string;
  lastRunAt: string | null;
}

// Mirrors GET/POST /api/schedules (backend/app/api/routers/schedules.py).
export type ScheduleResult = "done" | "error" | "misfired";

export interface Schedule {
  id: string;
  name: string;
  templateId: string;
  cadence: string;
  timezone: string;
  enabled: boolean;
  nextRunAt: string | null;
  lastRunAt: string | null;
  lastResult: ScheduleResult | null;
  lastJobId: string | null;
}

// GET /api/schedules/{id}/runs -- no new/changed/disappeared counts: there is
// no place-identity tracking across separate jobs to diff against yet.
export interface ScheduleRun {
  jobId: string;
  startedAt: string;
  durationSeconds: number;
  targetsTotal: number;
  placesFound: number;
  resultsCount: number;
  status: JobStatus;
}

// XLSX/KML are real; JSONL/Sheets are Figma-forward-compat only -- the
// backend has no writer for either (docs/SCREENLIST.md's own note on the
// Export screen). Kept out of this union so the format picker can't offer them.
export type ExportFormat = "csv" | "xlsx" | "kml";

// Mirrors app/db/models/export.py::COLUMN_GROUPS. "reviews" from the Figma
// IDENTITY group is deliberately absent -- no review-count field exists.
export type ExportColumnGroup = "identity" | "contact" | "location" | "sentiment" | "scoring";

export const EXPORT_COLUMN_GROUPS: { key: ExportColumnGroup; label: string; fields: string }[] = [
  { key: "identity", label: "Identity", fields: "Name · Category · Rating · Reviews · Decision Maker" },
  { key: "contact", label: "Contact", fields: "Phone · Mobile · Website · Email · Socials" },
  { key: "location", label: "Location", fields: "Address · City · State · Zip · Lat/Lng" },
  { key: "sentiment", label: "Sentiment", fields: "Sentiment Score · Label · Customer Pain Points" },
  { key: "scoring", label: "Scoring", fields: "Score · Signals" },
];

// Only "all" does anything server-side today -- see Export.row_scope's
// column comment on why filter/selection scopes aren't wired yet.
export type ExportRowScope = "all";

// Mirrors GET/POST /api/exports (backend/app/api/routers/exports.py).
export interface ExportRecord {
  id: string;
  jobId: string;
  format: ExportFormat;
  status: "pending" | "running" | "done" | "error";
  columns: ExportColumnGroup[] | null;
  rowScope: ExportRowScope | null;
  rowCount: number | null;
  sizeBytes: number | null;
  downloadUrl?: string;
  generatedAt?: string;
  expiresAt?: string;
  expired?: boolean;
}

// Mirrors GET/POST /api/suppression (backend/app/api/routers/suppression.py).
// Global (install-wide, like AppSettings) -- not scoped per job or per user.
export type SuppressionKind = "domain" | "email" | "place";

export interface SuppressionEntry {
  id: string;
  kind: SuppressionKind;
  value: string;
  reason: string | null;
  createdBy: string;
  createdAt: string;
  /** Live count of results still matching this rule right now -- should be
   * 0 in steady state, since a match is deleted the moment the rule exists. */
  rowCount: number;
}

// Only present on the POST response (create), not on list rows.
export interface SuppressionCreateResponse extends SuppressionEntry {
  rowsRemoved: number;
}

export interface SuppressionBulkResponse {
  created: number;
  skipped: number;
  rowsRemoved: number;
}

export type IntegrationProvider = "webhooks" | "slack" | "hubspot" | "pipedrive" | "gohighlevel" | "rest" | "sheets";
export type IntegrationStatus = "connected" | "not_connected";

export interface IntegrationCard {
  provider: IntegrationProvider;
  status: IntegrationStatus;
  /** Only "webhooks" has a real CONFIGURE flow today -- see backend
   * app/db/models/integration.py for why the rest don't yet. */
  configurable: boolean;
  lastEventAt: string | null;
  lastEventSummary: string | null;
}

export interface WebhookConfig {
  provider: "webhooks";
  status: IntegrationStatus;
  url: string | null;
  events: string[];
  availableEvents: string[];
  signingSecretMasked: string | null;
  lastEventAt: string | null;
  lastEventSummary: string | null;
}

export interface WebhookSecretResponse extends WebhookConfig {
  /** Full secret, present only on the rotate response -- shown once. */
  signingSecret: string;
}

// Mirrors GET/POST /api/team (backend/app/api/routers/team.py). No
// multi-tenancy in this app -- every row is the one workspace's member list.
export type TeamMemberStatus = "active" | "disabled";

export interface RoleMatrixRow {
  capability: string;
  owner: boolean;
  operator: boolean;
  viewer: boolean;
}

export interface TeamMember {
  id: string;
  email: string;
  role: TeamRole;
  status: TeamMemberStatus;
  lastSeenAt: string | null;
  /** True within the server's "Online now" freshness window (2 min);
   * otherwise render a relative time from `lastSeenAt` on the frontend. */
  onlineNow: boolean;
}

export interface TeamResponse {
  roleMatrix: RoleMatrixRow[];
  seats: { used: number; total: number };
  members: TeamMember[];
}

export interface InviteMemberResponse extends TeamMember {
  /** One-time provisioning password -- there's no email/self-signup in this
   * app, so this is the only place it's ever shown (backend/app/api/routers
   * /team.py::invite_member). */
  tempPassword: string;
}

// Mirrors GET/POST /api/proxies (backend/app/api/routers/proxies.py). DB-backed
// as of the Proxies screen cycle -- app/scraping/proxy/pool.py's "list" mode
// reads this table; "single"/"free" modes are separate and have no UI here.
export type ProxyStatus = "active" | "disabled" | "retired" | "cooling";
export type ProxyProtocol = "http" | "https" | "socks5";

export interface ProxyRecord {
  id: string;
  host: string;
  port: number;
  protocol: ProxyProtocol;
  country: string | null;
  status: ProxyStatus;
  successCount: number;
  failureCount: number;
  blockCount: number;
  /** Lifetime use count -- Figma's "LEASES" column. Not a concurrency gauge;
   * see app/db/models/proxy.py's Proxy.total_uses docstring. */
  totalUses: number;
  /** 0-100, or null if this proxy has never been used. */
  successRate: number | null;
  blockRate: number | null;
  avgLatencyMs: number | null;
  coolingUntil: string | null;
  lastUsedAt: string | null;
  createdAt: string;
}

export interface ProxyStats {
  healthy: number;
  cooling: number;
  /** disabled + retired combined -- see backend get_proxy_stats's comment. */
  retired: number;
  avgLatencyMs: number | null;
  /** Lifetime, not a rolling 1h window -- there's no timestamped event
   * history to compute a real window from, only running counters. */
  blockRatePct: number | null;
  total: number;
}

export interface ProxyTestResult {
  ok: boolean;
  detail: string;
  latencyMs: number;
  proxy: ProxyRecord;
}

export interface ProxyBulkResponse {
  created: number;
  skipped: number;
}

// Mirrors GET/POST/DELETE /api/api-keys (backend/app/api/routers/api_keys.py).
export type ApiKeyScope = "read_results" | "create_jobs" | "export" | "admin";

export interface ApiKeyRecord {
  id: string;
  label: string;
  /** e.g. "msk_live_7f2a" -- the only fragment of the key ever shown again. */
  prefix: string;
  scopes: ApiKeyScope[];
  createdAt: string;
  lastUsedAt: string | null;
  expiresAt: string | null;
  /** 30 daily request counts, oldest first. Real counts once API-key auth is
   * wired to any route (not yet) -- starts at 30 zeros, not fabricated. */
  usageDaily: number[];
}

export interface ApiKeysResponse {
  keys: ApiKeyRecord[];
}

export interface CreateApiKeyResponse extends ApiKeyRecord {
  /** Full plaintext key -- shown once, on this response only. */
  key: string;
}

// Mirrors GET /api/audit* (backend/app/api/routers/audit.py).
export interface AuditEvent {
  id: string;
  timestamp: string;
  actor: string | null;
  action: string;
  target: string | null;
  ip: string | null;
  success: boolean;
  /** Present only for actions that changed fields (e.g. settings.updated);
   * null means the row has no expandable before/after diff. */
  beforeAfter: { before: Record<string, unknown>; after: Record<string, unknown> } | null;
}

export interface AuditEventsResponse {
  events: AuditEvent[];
}

export interface AuditActorsResponse {
  actors: string[];
}

export interface AuditActionTypesResponse {
  actionTypes: string[];
}

// Mirrors GET /api/system (backend/app/api/routers/system.py). Figma's mock
// also shows BROWSER POOL/OBJECT STORE tiles and a RUN SEED action -- this
// app has neither subsystem (Playwright launches per-scrape, exports write
// to local disk) and the seed script isn't API-triggerable, so both are
// omitted rather than faked; see that router's docstring.
export interface ComponentStatus {
  status: "up" | "down";
  error?: string;
}

export interface SystemWorker {
  hostname: string;
  activeTasks: number;
  lastHeartbeat: string;
  online: boolean;
}

export interface SystemHealthResponse {
  components: {
    api: ComponentStatus;
    appDb: ComponentStatus;
    geoDb: ComponentStatus;
    redis: ComponentStatus;
    celeryWorkers: ComponentStatus;
  };
  queueDepth: {
    queued: number;
    dispatched: number;
    running: number;
    waiting: number;
  };
  workers: SystemWorker[];
  geoSeed: {
    countries: number;
    states: number;
    cities: number;
    postalCodes: number;
  };
  version: {
    api: string;
    playwright: string;
  };
}

// Mirrors /api/lead-sets (backend/app/api/routers/lead_sets.py).
export type LeadSetColor = "yellow" | "blue" | "green" | "pink" | "purple" | "sand";

export interface LeadSetMembershipRef {
  id: string;
  name: string;
  color: LeadSetColor;
}

export interface LeadSet {
  id: string;
  name: string;
  description: string | null;
  color: LeadSetColor;
  leadsCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface LeadSetSummary {
  allLeadsCount: number;
  unassignedCount: number;
  setsCount: number;
  jobsCount: number;
}

export interface LeadSetsResponse {
  items: LeadSet[];
  summary: LeadSetSummary;
}

export interface LeadSetStats {
  total: number;
  withEmail: number;
  withPhone: number;
  withMobile: number;
  withWebsite: number;
  withDecisionMaker: number;
  unclaimed: number;
  avgRating: number | null;
  jobBreakdown: { jobId: string; jobName: string | null; count: number }[];
}

export interface LeadSetDetail extends LeadSet {
  stats: LeadSetStats;
}

export interface MergeStats {
  added: number;
  skippedDuplicates: number;
  replacedOlder: number;
  totalCount: number;
}

export interface CreateLeadSetResponse extends LeadSet {
  mergeStats: MergeStats;
}

export interface AddMembersResponse extends MergeStats {
  set: LeadSet;
}

export interface RemoveMembersResponse {
  set: LeadSet;
  removed: number;
  totalCount: number;
}

export interface MoveMembersResponse extends MergeStats {
  sourceSet: LeadSet;
  targetSet: LeadSet;
  removedFromSource: number;
}

export interface SplitSetResponse extends MergeStats {
  newSet: LeadSet;
  sourceSet: LeadSet;
  removedFromSource: number;
}

export interface MergeSetsResponse {
  targetSet: LeadSet;
  mergeStats: MergeStats;
  deletedSources: number;
}

export interface LeadRow extends Result {
  jobName: string | null;
  jobSource: JobSource | null;
  score: LeadScore;
  sets: LeadSetMembershipRef[];
  dedupeKey: string;
}

export interface LeadFacetJob {
  id: string;
  name: string | null;
  source: JobSource;
  status: JobStatus;
  createdAt: string;
  leadsCount: number;
}

export interface LeadFacets {
  jobs: LeadFacetJob[];
  categories: string[];
  cities: string[];
  states: string[];
  tags: string[];
  sentiments: string[];
  statuses: LeadStatus[];
}

export type LeadFilterMatch = "all" | "any";

export type LeadFilterFieldType = "text" | "socials" | "number" | "score" | "boolean" | "date";

export type LeadFilterOp =
  | "is_empty"
  | "is_not_empty"
  | "contains"
  | "not_contains"
  | "equals"
  | "not_equals"
  | "starts_with"
  | "ends_with"
  | "eq"
  | "neq"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "is_true"
  | "is_false"
  | "after"
  | "before"
  | "on";

export interface LeadFilterRule {
  id: string;
  field: string;
  op: LeadFilterOp;
  value: string;
}

export interface LeadFilterSpec {
  match: LeadFilterMatch;
  rules: LeadFilterRule[];
}

export interface LeadIdsResponse {
  ids: string[];
  total: number;
  truncated: boolean;
}

// ------------------------------------------------------------------ Marketing

export type EmailAccountProvider = "gmail_oauth" | "gmail_smtp" | "smtp_imap";
export type EmailAccountStatus = "connected" | "error" | "disabled";

export type SocialAccountPlatform = "facebook" | "instagram" | "linkedin";
export type SocialAccountStatus =
  | "connected"
  | "needs_reauth"
  | "rate_limited"
  | "error"
  | "disabled";

export interface SocialAccount {
  id: string;
  platform: SocialAccountPlatform;
  label: string;
  accountHandle: string | null;
  profileUrl: string | null;
  status: SocialAccountStatus;
  dailyScrapeLimit: number;
  minIntervalS: number;
  scrapedTodayCount: number;
  cooldownUntil: string | null;
  lastScrapedAt: string | null;
  lastVerifiedAt: string | null;
  lastError: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface SocialAccountsResponse {
  items: SocialAccount[];
  interactiveLoginAvailable: boolean;
  defaults: {
    dailyScrapeLimit: number;
    minIntervalS: number;
  };
}

export interface EmailAccount {
  id: string;
  label: string;
  provider: EmailAccountProvider;
  emailAddress: string;
  senderName: string | null;
  signatureText: string | null;
  signatureHtml: string | null;
  status: EmailAccountStatus;
  dailySendLimit: number;
  effectiveDailyLimit: number;
  minSendIntervalS: number;
  warmupEnabled: boolean;
  warmupStartLimit: number;
  warmupDailyIncrement: number;
  warmupStartedAt: string | null;
  bouncePauseThresholdPct: number;
  pausedReason: string | null;
  sentTodayCount: number;
  lastSentAt: string | null;
  lastVerifiedAt: string | null;
  lastReplySyncAt: string | null;
  lastError: string | null;
  smtpHost: string | null;
  smtpPort: number | null;
  smtpSecurity: string | null;
  smtpUsername: string | null;
  imapHost: string | null;
  imapPort: number | null;
  imapSecurity: string | null;
  imapUsername: string | null;
  hasPassword: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface EmailTemplate {
  id: string;
  name: string;
  description: string | null;
  subject: string;
  bodyText: string;
  bodyHtml: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface MarketingToken {
  token: string;
  label: string;
  group: string;
  example: string;
}

export interface MarketingConfig {
  googleOAuthConfigured: boolean;
  googleRedirectUri: string;
  defaultDailyLimit: number;
  defaultMinIntervalS: number;
}

export type AutomationStatus = "draft" | "active" | "paused" | "stopped" | "completed";
export type EnrollmentStatus =
  | "pending"
  | "active"
  | "waiting"
  | "replied"
  | "bounced"
  | "suppressed"
  | "completed"
  | "failed"
  | "stopped";

export type AutomationNodeType =
  | "start"
  | "schedule_trigger"
  | "send_gmail"
  | "send_smtp"
  | "send_whatsapp"
  | "social_dm"
  | "delay"
  | "condition"
  | "ab_split"
  | "webhook"
  | "update_lead"
  | "lead_score_op"
  | "stop"
  // Enrichment, AI & CRM nodes
  | "find_website"
  | "deep_crawl"
  | "registry_lookup"
  | "xray_lookup"
  | "pattern_verify"
  | "waterfall_enrich"
  | "check_generic_email"
  | "verify_email_mx"
  | "tech_fingerprint"
  | "site_audit"
  | "clean_data"
  | "ai_icebreaker"
  | "ai_qualifier"
  | "move_to_lead_set"
  | "push_crm"
  | "sheets_append"
  | "facebook_scraper"
  | "instagram_scraper"
  | "linkedin_scraper";

export type ConditionRuleType =
  | "has_replied"
  | "not_replied"
  | "has_bounced"
  | "reply_contains"
  | "email_sent_ok"
  | "email_send_failed"
  | "emails_sent_gte"
  | "webhook_succeeded"
  | "webhook_failed"
  | "webhook_status_equals"
  | "webhook_response_contains"
  | "parent_enriched"
  | "parent_skipped"
  | "parent_failed"
  | "social_needs_reauth"
  | "social_rate_limited"
  | "email_is_generic"
  | "email_is_personal"
  | "mx_valid"
  | "mx_invalid"
  | "site_audit_has_issue"
  | "site_audit_passed"
  | "ai_qualified"
  | "ai_disqualified"
  | "in_variant"
  | "has_field"
  | "field_empty"
  | "field_contains"
  | "field_equals"
  | "tag_contains"
  | "tag_not_contains"
  | "status_equals"
  | "is_unclaimed"
  | "is_suppressed"
  | "rating_gte"
  | "rating_lte"
  | "reviews_gte"
  | "score_gte"
  | "score_lte"
  | "sentiment_equals";

export interface SendWindow {
  enabled: boolean;
  days: number[];
  startHour: string;
  endHour: string;
}

export type BatchDelayUnit = "seconds" | "minutes" | "hours" | "days";
export type BackpressureMode = "outbox" | "strict_wait";

export interface NodeRuntimeTelemetry {
  status: "idle" | "processing" | "cooldown" | "paused" | "blocked";
  paused?: boolean;
  accepting: boolean;
  blockReason?: string | null;
  batchSize: number;
  batchDelayAmount: number;
  batchDelayUnit: BatchDelayUnit;
  batchDelayJitterMin?: number;
  batchDelayJitterMax?: number;
  maxOutboxBatches?: number;
  backpressureMode?: BackpressureMode;
  batchItemTimeoutMinutes?: number;
  cooldownUntil: string | null;
  cooldownRemainingS: number;
  appliedCooldownSeconds?: number | null;
  lastBatchCompletedAt: string | null;
  activeBatchId: string | null;
  inBatchCount: number;
  waitingInNodeCount: number;
  inboxCount: number;
  inboxBatches: number;
  outboxCount: number;
  outboxBatches: number;
  totalBatchesProcessed: number;
  totalItemsProcessed: number;
  totalTimedOutItems?: number;
  lastBatchCount: number;
  nextRunAt?: string | null;
  lastRunAt?: string | null;
  lastEnrolledCount?: number;
  lastError?: string | null;
}

export interface EdgeQueueTelemetry {
  count: number;
  batches: number;
}

export interface NodeQueueEntry {
  enrollmentId: string;
  leadName: string | null;
  email: string | null;
  status: EnrollmentStatus;
  state: string;
  batchId: string | null;
  batchSeq: number;
  sourceHandle: string;
  targetNodeId: string;
  parentNodeId: string | null;
  nextExecuteAt: string | null;
  acceptedAt: string | null;
  enqueuedAt: string;
}

export interface NodeQueueInspection {
  nodeId: string;
  inbox: NodeQueueEntry[];
  inBatch: NodeQueueEntry[];
  waitingInNode: NodeQueueEntry[];
  outbox: NodeQueueEntry[];
}

export interface AutomationNodeData extends Record<string, unknown> {
  label?: string;
  // Per-node batching, jitter, backpressure & timeout (applies to every node)
  batchSize?: number;
  batchDelayAmount?: number;
  batchDelayUnit?: BatchDelayUnit;
  batchDelayJitterMin?: number;
  batchDelayJitterMax?: number;
  maxOutboxBatches?: number;
  backpressureMode?: BackpressureMode;
  batchItemTimeoutMinutes?: number;
  // Send Gmail / Send SMTP
  accountId?: string;
  accountIds?: string[];
  templateId?: string;
  subject?: string;
  bodyText?: string;
  bodyHtml?: string;
  replyInThread?: boolean;
  includeUnsubscribeHeader?: boolean;
  // A/B Split
  variantAPercent?: number;
  // Webhook
  url?: string;
  method?: "POST" | "PUT" | "PATCH";
  headersJson?: string;
  bodyJson?: string;
  saveResponseFields?: Record<string, string>;
  timeoutSeconds?: number;
  // Enrichment / AI / CRM
  overwrite?: boolean;
  // Social Scraper Nodes (facebook_scraper / instagram_scraper / linkedin_scraper)
  socialAccountIds?: string[];
  autoBackfillContacts?: boolean;
  skipIfScrapedWithinDays?: number;
  extractPosts?: boolean;
  onSessionError?: "pause_wait" | "skip";
  replaceDirectoryUrls?: boolean;
  useSearchApiFallback?: boolean;
  maxPages?: number;
  registry?:
    | "auto"
    | "nppes"
    | "companies_house"
    | "france_rne"
    | "norway_brreg"
    | "denmark_cvr"
    | "propublica_nonprofit"
    | "nz_nzbn"
    | "au_abn"
    | "gleif"
    | "opencorporates";
  provider?: string;
  titles?: string;
  onlyIfMissingOrGeneric?: boolean;
  providers?: string[];
  acceptCatchAll?: boolean;
  maxCandidates?: number;
  checkMode?: "any_personal" | "primary_only";
  promotePersonalEmail?: boolean;
  mxCheckMode?: "any_valid" | "primary_only";
  promoteValidEmail?: boolean;
  rejectDisposable?: boolean;
  failOpenOnTimeout?: boolean;
  slowThresholdMs?: number;
  addIssueTags?: boolean;
  appendIssuesToPainPoints?: boolean;
  stripLegalSuffixes?: boolean;
  titleCaseCity?: boolean;
  normalizeWebsite?: boolean;
  normalizePhones?: boolean;
  normalizeEmails?: boolean;
  criteria?: string;
  applyAiTags?: boolean;
  failOpenOnError?: boolean;
  model?: string;
  tone?: "conversational" | "warm" | "direct" | "consultative";
  customInstructions?: string;
  targetLeadSetId?: string;
  removeFromSource?: boolean;
  skipIfAlreadySynced?: boolean;
  // Delay
  amount?: number;
  unit?: "minutes" | "hours" | "days";
  jitterMinMinutes?: number;
  jitterMaxMinutes?: number;
  waitForSendWindow?: boolean;
  // Condition
  ruleType?: ConditionRuleType;
  field?: string;
  value?: string;
  waitForReplyHours?: number;
  // Update Lead
  setStatus?: LeadStatus | "";
  addTags?: string[];
  removeTags?: string[];
  setSuppressed?: boolean | null;
  // Schedule / Cron Trigger
  cronExpression?: string;
  timezone?: string;
  leadSetId?: string;
  filterRule?: string;
  filterValue?: string;
  batchLimit?: number;
  allowReenroll?: boolean;
  runOnActivate?: boolean;
  // Send WhatsApp
  messageMode?: "text" | "template";
  templateName?: string;
  templateLang?: string;
  templateParams?: string;
  contentSid?: string;
  fallbackMobile?: boolean;
  fallbackPhone?: boolean;
  // Social DM / Follow-up Task
  dmMode?: "task" | "api" | "api_with_task_fallback";
  platform?: "auto" | "linkedin" | "instagram" | "facebook" | "twitter";
  messageText?: string;
  taskTitle?: string;
  dueInDays?: number;
  assignedToUserId?: string;
  heyreachCampaignId?: string;
  skipIfNoProfileUrl?: boolean;
  // Google Sheets / Airtable Append Row
  spreadsheetId?: string;
  sheetTab?: string;
  airtableBaseId?: string;
  airtableTableName?: string;
  columnMapping?: { header: string; value: string }[];
  dedupeByField?: string;
  updateOnDuplicate?: boolean;
  createHeadersIfEmpty?: boolean;
  // Lead Score / Math Operation
  operation?: "add" | "subtract" | "set_delta" | "reset_delta" | "recalculate";
  points?: number;
  reason?: string;
  dedupePerNode?: boolean;
}

export interface AutomationGraphNode {
  id: string;
  type: AutomationNodeType;
  position: { x: number; y: number };
  data: AutomationNodeData;
}

export interface AutomationGraphEdge {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  label?: string;
}

export interface AutomationGraph {
  nodes: AutomationGraphNode[];
  edges: AutomationGraphEdge[];
  viewport?: { x: number; y: number; zoom: number };
}

export interface GraphValidationIssue {
  nodeId: string | null;
  message: string;
}

export interface GraphValidationResult {
  valid: boolean;
  errors: GraphValidationIssue[];
  warnings: GraphValidationIssue[];
}

export interface AutomationStats {
  total: number;
  pending: number;
  active: number;
  waiting: number;
  replied: number;
  bounced: number;
  suppressed: number;
  completed: number;
  failed: number;
  stopped: number;
  emailsSent: number;
  stepsExecuted?: number;
  stepsEnriched?: number;
  stepsSkipped?: number;
  stepsFailed?: number;
  stepsWebhooks?: number;
  stepsBranched?: number;
  stepsLeadUpdates?: number;
  lastActivityAt?: string | null;
  nodeCounts: Record<string, number>;
}

export interface Automation {
  id: string;
  name: string;
  description: string | null;
  leadSetId: string | null;
  leadSetName: string | null;
  leadSetColor: string | null;
  status: AutomationStatus;
  primaryType?: string;
  typeTags?: string[];
  categories?: string[];
  hasEmailNodes?: boolean;
  actionNodeCount?: number;
  autoEnrollNewLeads: boolean;
  scheduleCron: string | null;
  timezone: string;
  sendWindow: SendWindow;
  stopOnReply: boolean;
  stopOnBounce: boolean;
  respectSuppression: boolean;
  verifyMxBeforeSend: boolean;
  includeUnsubscribeFooter: boolean;
  bouncePauseThresholdPct: number;
  pausedReason: string | null;
  nextRunAt: string | null;
  lastSyncedAt: string | null;
  startedAt: string | null;
  pausedAt: string | null;
  createdAt: string;
  updatedAt: string;
  stats: AutomationStats;
  nodeRuntime?: Record<string, NodeRuntimeTelemetry>;
  edgeQueues?: Record<string, EdgeQueueTelemetry>;
  graph?: AutomationGraph;
  validation?: GraphValidationResult;
  newlyEnrolled?: number;
}

export interface AutomationsResponse {
  items: Automation[];
  summary: {
    activeAutomations: number;
    pausedAutomations?: number;
    totalAutomations: number;
    totalEnrolled: number;
    uniqueEnrolled?: number;
    totalRunning?: number;
    totalInactiveQueued?: number;
    totalCompleted?: number;
    totalFailed?: number;
    totalStopped?: number;
    totalStepsExecuted?: number;
    totalEnriched?: number;
    totalSent: number;
    totalReplied: number;
    totalBounced: number;
  };
}

export interface AutomationEnrollment {
  id: string;
  resultId: string;
  leadName: string | null;
  leadCity: string | null;
  leadStatus: string | null;
  recipientEmail: string | null;
  status: EnrollmentStatus;
  currentNodeId: string | null;
  queueState?: "inbox" | "outbox" | "in_batch" | "waiting_node" | null;
  queuedBatchSeq?: number | null;
  queuedBatchId?: string | null;
  queueParentNodeId?: string | null;
  nextExecuteAt: string | null;
  attempts: number;
  repliedAt: string | null;
  bouncedAt: string | null;
  lastError: string | null;
  enrolledAt: string;
  completedAt: string | null;
  updatedAt: string;
}

export interface AutomationStepLog {
  id: string;
  nodeId: string;
  nodeType: string;
  outcome: string;
  summary: string;
  details: Record<string, unknown>;
  createdAt: string;
}

export interface AutomationMessage {
  id: string;
  nodeId: string;
  direction: "outbound" | "inbound" | "bounce";
  channel?: "email" | "whatsapp";
  provider?: string | null;
  senderEmail: string | null;
  recipientEmail: string | null;
  recipientPhone?: string | null;
  subject: string;
  bodyText?: string;
  bodyHtml?: string | null;
  status: string;
  error: string | null;
  sentAt: string;
}

export interface MessagingKeyEntry {
  configured: boolean;
  source: "settings" | "env" | null;
  masked: string | null;
  value: string | null;
  group: string;
  isSecret: boolean;
}

export interface MessagingKeysResponse {
  keys: Record<string, MessagingKeyEntry>;
  ready: {
    metaWhatsapp: boolean;
    twilioWhatsapp: boolean;
    unipile: boolean;
    heyreach: boolean;
    airtable: boolean;
    googleSheets: boolean;
  };
  googleSheetsEnvPathConfigured: boolean;
}

export type FollowUpTaskStatus = "open" | "done" | "skipped";
export type FollowUpTaskPlatform = "linkedin" | "instagram" | "facebook" | "twitter" | "other";

export interface FollowUpTask {
  id: string;
  automationId: string | null;
  automationName: string | null;
  enrollmentId: string | null;
  resultId: string | null;
  leadName: string | null;
  leadCity: string | null;
  leadPhone: string | null;
  leadEmail: string | null;
  nodeId: string | null;
  assignedToUserId: string | null;
  assignedToEmail: string | null;
  platform: FollowUpTaskPlatform;
  targetUrl: string | null;
  title: string;
  messageText: string;
  notes: string | null;
  status: FollowUpTaskStatus;
  apiProvider: string | null;
  apiStatus: string | null;
  apiError: string | null;
  dueAt: string | null;
  completedAt: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface FollowUpTasksResponse {
  total: number;
  page: number;
  pageSize: number;
  openCount: number;
  items: FollowUpTask[];
}

export interface EnrollmentTimelineResponse {
  enrollment: {
    id: string;
    leadName: string | null;
    recipientEmail: string | null;
    status: EnrollmentStatus;
    currentNodeId: string | null;
    repliedAt: string | null;
    bouncedAt: string | null;
    lastError: string | null;
  };
  steps: AutomationStepLog[];
  messages: AutomationMessage[];
}

export interface SampleLead {
  id: string;
  name: string | null;
  email: string | null;
  city: string | null;
  decisionMaker: string | null;
}

export interface SampleLeadsResponse {
  totalInSet: number;
  withEmailCount: number;
  items: SampleLead[];
}

export interface PreviewEmailResponse {
  subject: string;
  bodyText: string;
  bodyHtml: string | null;
  lead: {
    id: string | null;
    name: string | null;
    email: string | null;
    city: string | null;
  };
}

export interface MarketingAlertSettings {
  webhookUrl: string;
  alertOnReply: boolean;
  alertOnAccountError: boolean;
  alertOnBouncePause: boolean;
}

export interface EnrichmentKeyStatus {
  configured: boolean;
  masked: string | null;
  group: "xray" | "verifier" | "registry";
}

export interface EnrichmentKeysResponse {
  keys: Record<string, EnrichmentKeyStatus>;
  sharedKeys: {
    anthropicConfigured: boolean;
    waterfallProvidersConfigured: string[];
  };
}

export interface SimulationStep {
  nodeId: string;
  nodeType: string;
  label: string;
  action: string;
  summary: string;
  batchNote?: string;
  subject?: string;
  bodyText?: string;
  simulatedAt?: string;
}

export interface SimulationResponse {
  ok: boolean;
  error?: string;
  suppressed?: boolean;
  lead?: { id: string; name: string | null; email: string | null };
  trace: SimulationStep[];
}

export interface MarketingInboxItem {
  id: string;
  enrollmentId: string;
  automationId: string;
  automationName: string;
  leadName: string | null;
  leadCity: string | null;
  senderEmail: string | null;
  recipientPhone?: string | null;
  channel?: "email" | "whatsapp";
  provider?: string | null;
  accountId: string | null;
  subject: string;
  bodyText: string;
  receivedAt: string;
  readAt: string | null;
  enrollmentStatus: EnrollmentStatus;
}

export interface MarketingAnalyticsResponse {
  overview: {
    totalAutomations: number;
    activeAutomations: number;
    pausedAutomations?: number;
    draftAutomations?: number;
    totalEnrolled: number;
    uniqueEnrolled?: number;
    runningEnrollments?: number;
    inactiveQueuedEnrollments?: number;
    completedEnrollments?: number;
    failedEnrollments?: number;
    stoppedEnrollments?: number;
    suppressedEnrollments?: number;
    completionRatePct?: number;
    failureRatePct?: number;
    totalStepsExecuted?: number;
    stepsSucceeded?: number;
    stepsFailed?: number;
    stepSuccessRatePct?: number;
    stepsEnriched?: number;
    stepsSkipped?: number;
    stepsBranched?: number;
    stepsWebhooksSent?: number;
    stepsLeadUpdates?: number;
    totalSent: number;
    totalReplied: number;
    totalBounced: number;
    replyRatePct: number;
    bounceRatePct: number;
  };
  categories?: {
    category: string;
    label: string;
    flowsCount: number;
    runs: number;
    enriched: number;
    failed: number;
    successRatePct: number;
  }[];
  stepOutcomes?: {
    outcome: string;
    count: number;
    pct: number;
  }[];
  nodePerformance?: {
    nodeType: string;
    category: string;
    categoryLabel: string;
    runs: number;
    succeeded: number;
    enriched: number;
    skipped: number;
    skippedPct?: number;
    failed: number;
    successRatePct: number;
    activeSuccessRatePct?: number | null;
  }[];
  dailyActivity?: {
    date: string;
    total: number;
    enriched: number;
    emailsSent: number;
    actions: number;
    failed: number;
  }[];
  automations: {
    id: string;
    name: string;
    status: AutomationStatus;
    primaryType?: string;
    typeTags?: string[];
    hasEmailNodes?: boolean;
    enrolled: number;
    running?: number;
    queuedInactive?: number;
    completed: number;
    failed?: number;
    stopped?: number;
    suppressed: number;
    stepsExecuted?: number;
    stepsEnriched?: number;
    stepsFailed?: number;
    completionRatePct?: number;
    failureRatePct?: number;
    lastActivityAt?: string | null;
    sent: number;
    replied: number;
    bounced: number;
    replyRatePct: number;
    bounceRatePct: number;
    pausedReason: string | null;
  }[];
  accounts: {
    id: string;
    label: string;
    emailAddress: string;
    provider: EmailAccountProvider;
    status: EmailAccountStatus;
    sentToday: number;
    effectiveDailyLimit: number;
    dailySendLimit: number;
    warmupEnabled: boolean;
    totalSent: number;
    totalReplied: number;
    totalBounced: number;
    replyRatePct: number;
    bounceRatePct: number;
    pausedReason: string | null;
  }[];
  abVariants: {
    variant: string;
    enrolled: number;
    sent: number;
    replied: number;
    bounced: number;
    replyRatePct: number;
    bounceRatePct: number;
  }[];
}
