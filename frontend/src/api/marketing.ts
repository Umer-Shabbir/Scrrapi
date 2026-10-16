import { api } from "./client";
import type {
  Automation,
  AutomationEnrollment,
  AutomationGraph,
  AutomationsResponse,
  EmailAccount,
  EmailTemplate,
  EnrichmentKeysResponse,
  EnrollmentTimelineResponse,
  FollowUpTask,
  FollowUpTaskPlatform,
  FollowUpTaskStatus,
  FollowUpTasksResponse,
  GraphValidationResult,
  MarketingAlertSettings,
  MarketingAnalyticsResponse,
  MarketingConfig,
  MarketingInboxItem,
  MarketingToken,
  MessagingKeysResponse,
  NodeQueueInspection,
  NodeRuntimeTelemetry,
  PreviewEmailResponse,
  SampleLeadsResponse,
  SendWindow,
  SimulationResponse,
  SocialAccount,
  SocialAccountPlatform,
  SocialAccountsResponse,
} from "../types";

export interface SmtpAccountPayload {
  label: string;
  provider: "gmail_smtp" | "smtp_imap";
  emailAddress: string;
  senderName?: string;
  signatureText?: string;
  signatureHtml?: string;
  dailySendLimit?: number;
  minSendIntervalS?: number;
  warmupEnabled?: boolean;
  warmupStartLimit?: number;
  warmupDailyIncrement?: number;
  bouncePauseThresholdPct?: number;
  smtpHost?: string;
  smtpPort?: number;
  smtpSecurity?: "ssl" | "starttls" | "none";
  smtpUsername?: string;
  smtpPassword: string;
  imapHost?: string;
  imapPort?: number;
  imapSecurity?: "ssl" | "starttls" | "none";
  imapUsername?: string;
  imapPassword?: string;
  verifyOnSave?: boolean;
}

export const marketingApi = {
  getConfig: () => api.get<MarketingConfig>("/api/marketing/config"),
  getTokens: () => api.get<{ tokens: MarketingToken[] }>("/api/marketing/tokens"),

  // Email Accounts
  listAccounts: () => api.get<{ items: EmailAccount[] }>("/api/marketing/accounts"),
  getGmailAuthUrl: (label?: string) =>
    api.get<{ url: string }>(
      `/api/marketing/accounts/gmail/auth-url${label ? `?label=${encodeURIComponent(label)}` : ""}`,
    ),
  createSmtpAccount: (payload: SmtpAccountPayload) =>
    api.post<EmailAccount>("/api/marketing/accounts/smtp", payload),
  updateAccount: (id: string, payload: Partial<SmtpAccountPayload> & { status?: "connected" | "disabled" }) =>
    api.patch<EmailAccount>(`/api/marketing/accounts/${id}`, payload),
  deleteAccount: (id: string) => api.del<void>(`/api/marketing/accounts/${id}`),
  testAccount: (id: string) =>
    api.post<{ ok: boolean; checks: Record<string, string>; account: EmailAccount }>(
      `/api/marketing/accounts/${id}/test`,
    ),
  testSendAccount: (id: string, payload: { to: string; subject?: string; bodyText?: string; bodyHtml?: string }) =>
    api.post<{ ok: boolean; messageId: string }>(`/api/marketing/accounts/${id}/test-send`, payload),

  // Email Templates
  listTemplates: () => api.get<{ items: EmailTemplate[] }>("/api/marketing/templates"),
  createTemplate: (payload: {
    name: string;
    description?: string;
    subject: string;
    bodyText: string;
    bodyHtml?: string | null;
  }) => api.post<EmailTemplate>("/api/marketing/templates", payload),
  updateTemplate: (
    id: string,
    payload: {
      name?: string;
      description?: string;
      subject?: string;
      bodyText?: string;
      bodyHtml?: string | null;
    },
  ) => api.patch<EmailTemplate>(`/api/marketing/templates/${id}`, payload),
  deleteTemplate: (id: string) => api.del<void>(`/api/marketing/templates/${id}`),
  duplicateTemplate: (id: string) =>
    api.post<EmailTemplate>(`/api/marketing/templates/${id}/duplicate`),
  previewTemplate: (payload: {
    subject: string;
    bodyText: string;
    bodyHtml?: string | null;
    resultId?: string | null;
    leadSetId?: string | null;
    accountId?: string | null;
  }) => api.post<PreviewEmailResponse>("/api/marketing/templates/preview", payload),

  // Automations
  listAutomations: () => api.get<AutomationsResponse>("/api/marketing/automations"),
  createAutomation: (payload: {
    name: string;
    description?: string;
    leadSetId?: string | null;
    autoEnrollNewLeads?: boolean;
    scheduleCron?: string | null;
    timezone?: string;
    sendWindow?: SendWindow;
    stopOnReply?: boolean;
    stopOnBounce?: boolean;
    respectSuppression?: boolean;
    verifyMxBeforeSend?: boolean;
    includeUnsubscribeFooter?: boolean;
    bouncePauseThresholdPct?: number;
    graph?: AutomationGraph;
  }) => api.post<Automation>("/api/marketing/automations", payload),
  getAutomation: (id: string) => api.get<Automation>(`/api/marketing/automations/${id}`),
  updateAutomation: (
    id: string,
    payload: {
      name?: string;
      description?: string;
      leadSetId?: string | null;
      autoEnrollNewLeads?: boolean;
      scheduleCron?: string | null;
      timezone?: string;
      sendWindow?: SendWindow;
      stopOnReply?: boolean;
      stopOnBounce?: boolean;
      respectSuppression?: boolean;
      verifyMxBeforeSend?: boolean;
      includeUnsubscribeFooter?: boolean;
      bouncePauseThresholdPct?: number;
      graph?: AutomationGraph;
    },
  ) => api.patch<Automation>(`/api/marketing/automations/${id}`, payload),
  deleteAutomation: (id: string) => api.del<void>(`/api/marketing/automations/${id}`),
  duplicateAutomation: (id: string) =>
    api.post<Automation>(`/api/marketing/automations/${id}/duplicate`),
  validateAutomation: (id: string) =>
    api.post<GraphValidationResult>(`/api/marketing/automations/${id}/validate`),
  startAutomation: (id: string) =>
    api.post<Automation>(`/api/marketing/automations/${id}/start`),
  pauseAutomation: (id: string) =>
    api.post<Automation>(`/api/marketing/automations/${id}/pause`),
  resumeAutomation: (id: string) =>
    api.post<Automation>(`/api/marketing/automations/${id}/resume`),
  stopAutomation: (id: string) =>
    api.post<Automation>(`/api/marketing/automations/${id}/stop`),
  runAutomationNow: (id: string) =>
    api.post<{ ok: boolean; newlyEnrolled: number }>(`/api/marketing/automations/${id}/run-now`),
  testNodeEmail: (
    id: string,
    payload: {
      accountId: string;
      to: string;
      subject: string;
      bodyText: string;
      bodyHtml?: string | null;
      resultId?: string | null;
    },
  ) => api.post<{ ok: boolean; messageId: string; subject: string }>(`/api/marketing/automations/${id}/test-node`, payload),
  getSampleLeads: (id: string) =>
    api.get<SampleLeadsResponse>(`/api/marketing/automations/${id}/sample-leads`),
  listEnrollments: (
    id: string,
    params: { status?: string; q?: string; page?: number; pageSize?: number } = {},
  ) => {
    const qs = new URLSearchParams();
    if (params.status && params.status !== "all") qs.set("status", params.status);
    if (params.q) qs.set("q", params.q);
    if (params.page) qs.set("page", String(params.page));
    if (params.pageSize) qs.set("page_size", String(params.pageSize));
    const query = qs.toString();
    return api.get<{ total: number; page: number; pageSize: number; items: AutomationEnrollment[] }>(
      `/api/marketing/automations/${id}/enrollments${query ? `?${query}` : ""}`,
    );
  },
  getEnrollmentTimeline: (automationId: string, enrollmentId: string) =>
    api.get<EnrollmentTimelineResponse>(
      `/api/marketing/automations/${automationId}/enrollments/${enrollmentId}/timeline`,
    ),
  stopEnrollment: (automationId: string, enrollmentId: string) =>
    api.post<{ ok: boolean; status: string }>(
      `/api/marketing/automations/${automationId}/enrollments/${enrollmentId}/stop`,
    ),
  retryEnrollment: (automationId: string, enrollmentId: string) =>
    api.post<{ ok: boolean; status: string }>(
      `/api/marketing/automations/${automationId}/enrollments/${enrollmentId}/retry`,
    ),
  getNodeQueues: (automationId: string, nodeId: string) =>
    api.get<NodeQueueInspection>(`/api/marketing/automations/${automationId}/nodes/${nodeId}/queues`),
  resetNodeCooldown: (automationId: string, nodeId: string) =>
    api.post<{ ok: boolean; nodeRuntime: Record<string, NodeRuntimeTelemetry> }>(
      `/api/marketing/automations/${automationId}/nodes/${nodeId}/reset-cooldown`,
    ),
  toggleNodePause: (automationId: string, nodeId: string) =>
    api.post<{ ok: boolean; paused: boolean; nodeRuntime: Record<string, NodeRuntimeTelemetry> }>(
      `/api/marketing/automations/${automationId}/nodes/${nodeId}/toggle-pause`,
    ),
  releaseNodeBatch: (automationId: string, nodeId: string) =>
    api.post<{ ok: boolean; releasedCount: number; nodeRuntime: Record<string, NodeRuntimeTelemetry> }>(
      `/api/marketing/automations/${automationId}/nodes/${nodeId}/release-batch`,
    ),
  pauseAllAutomations: () =>
    api.post<{ ok: boolean; pausedCount: number }>("/api/marketing/automations/pause-all"),
  simulateAutomation: (
    id: string,
    payload: {
      resultId?: string | null;
      simulateReplied?: boolean;
      simulateBounced?: boolean;
      simulateAbVariant?: "a" | "b";
    },
  ) => api.post<SimulationResponse>(`/api/marketing/automations/${id}/simulate`, payload),

  // Settings & Alerts
  getSettings: () => api.get<MarketingAlertSettings>("/api/marketing/settings"),
  saveSettings: (payload: Partial<MarketingAlertSettings>) =>
    api.put<MarketingAlertSettings>("/api/marketing/settings", payload),
  testAlert: () => api.post<{ ok: boolean }>("/api/marketing/settings/test-alert"),
  getEnrichmentKeys: () => api.get<EnrichmentKeysResponse>("/api/marketing/enrichment-keys"),
  saveEnrichmentKeys: (payload: Record<string, string | null>) =>
    api.put<EnrichmentKeysResponse>("/api/marketing/enrichment-keys", payload),
  getMessagingKeys: () => api.get<MessagingKeysResponse>("/api/marketing/messaging-keys"),
  saveMessagingKeys: (payload: Record<string, string | null>) =>
    api.put<MessagingKeysResponse>("/api/marketing/messaging-keys", payload),
  triggerScheduleNow: (automationId: string, nodeId?: string) =>
    api.post<{ ok: boolean; enrolled: number }>(
      `/api/marketing/automations/${automationId}/trigger-schedule`,
      nodeId ? { nodeId } : undefined,
    ),

  // Follow-Up Tasks (Social DM Queue)
  listTasks: (
    params: {
      status?: FollowUpTaskStatus | "";
      platform?: FollowUpTaskPlatform | "";
      automationId?: string;
      q?: string;
      page?: number;
      pageSize?: number;
    } = {},
  ) => {
    const qs = new URLSearchParams();
    if (params.status) qs.set("status", params.status);
    if (params.platform) qs.set("platform", params.platform);
    if (params.automationId) qs.set("automationId", params.automationId);
    if (params.q) qs.set("q", params.q);
    if (params.page) qs.set("page", String(params.page));
    if (params.pageSize) qs.set("pageSize", String(params.pageSize));
    const query = qs.toString();
    return api.get<FollowUpTasksResponse>(`/api/marketing/tasks${query ? `?${query}` : ""}`);
  },
  createTask: (payload: {
    resultId?: string;
    automationId?: string;
    platform: FollowUpTaskPlatform;
    targetUrl?: string;
    title: string;
    messageText?: string;
    notes?: string;
    dueAt?: string;
  }) => api.post<FollowUpTask>("/api/marketing/tasks", payload),
  updateTask: (
    taskId: string,
    payload: {
      status?: FollowUpTaskStatus;
      messageText?: string;
      notes?: string | null;
      targetUrl?: string | null;
      title?: string;
      assignedToUserId?: string | null;
      dueAt?: string | null;
    },
  ) => api.patch<FollowUpTask>(`/api/marketing/tasks/${taskId}`, payload),
  bulkUpdateTasks: (taskIds: string[], status: FollowUpTaskStatus) =>
    api.post<{ updated: number }>("/api/marketing/tasks/bulk", { taskIds, status }),
  deleteTask: (taskId: string) => api.del<{ ok: boolean }>(`/api/marketing/tasks/${taskId}`),

  // Unified Replies Inbox
  listInbox: (params: { unreadOnly?: boolean; channel?: "email" | "whatsapp" | ""; q?: string } = {}) => {
    const qs = new URLSearchParams();
    if (params.unreadOnly) qs.set("unreadOnly", "true");
    if (params.channel) qs.set("channel", params.channel);
    if (params.q) qs.set("q", params.q);
    const query = qs.toString();
    return api.get<{ items: MarketingInboxItem[]; unreadCount: number }>(
      `/api/marketing/inbox${query ? `?${query}` : ""}`,
    );
  },
  markInboxRead: (messageId: string) =>
    api.post<{ ok: boolean; readAt: string }>(`/api/marketing/inbox/${messageId}/read`),
  replyInbox: (enrollmentId: string, payload: { bodyText: string; subject?: string; accountId?: string }) =>
    api.post<{ ok: boolean; messageId: string }>(`/api/marketing/inbox/${enrollmentId}/reply`, payload),

  // Analytics
  getAnalytics: () => api.get<MarketingAnalyticsResponse>("/api/marketing/analytics"),

  // Social Accounts (Facebook / Instagram / LinkedIn)
  listSocialAccounts: (platform?: SocialAccountPlatform) =>
    api.get<SocialAccountsResponse>(
      `/api/marketing/social-accounts${platform ? `?platform=${encodeURIComponent(platform)}` : ""}`,
    ),
  importSocialAccount: (payload: {
    platform: SocialAccountPlatform;
    label: string;
    sessionJson: string;
    accountHandle?: string;
    dailyScrapeLimit?: number;
    minIntervalS?: number;
    verifyOnSave?: boolean;
  }) => api.post<SocialAccount>("/api/marketing/social-accounts/import", payload),
  interactiveSocialLogin: (payload: {
    platform: SocialAccountPlatform;
    label: string;
    dailyScrapeLimit?: number;
    minIntervalS?: number;
  }) => api.post<SocialAccount>("/api/marketing/social-accounts/interactive-login", payload),
  updateSocialAccount: (
    id: string,
    payload: {
      label?: string;
      accountHandle?: string | null;
      status?: "connected" | "disabled";
      dailyScrapeLimit?: number;
      minIntervalS?: number;
    },
  ) => api.patch<SocialAccount>(`/api/marketing/social-accounts/${id}`, payload),
  reauthSocialAccount: (
    id: string,
    payload: { mode: "import" | "interactive"; sessionJson?: string; verifyOnSave?: boolean },
  ) => api.post<SocialAccount>(`/api/marketing/social-accounts/${id}/reauth`, payload),
  verifySocialAccount: (id: string) =>
    api.post<{ ok: boolean; error: string | null; account: SocialAccount }>(
      `/api/marketing/social-accounts/${id}/verify`,
    ),
  deleteSocialAccount: (id: string) => api.del<void>(`/api/marketing/social-accounts/${id}`),
};
