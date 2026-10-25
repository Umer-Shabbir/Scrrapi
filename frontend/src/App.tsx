import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import AppLayout from "./components/AppLayout";
import RequireAuth from "./components/RequireAuth";
import Account from "./pages/Account";
import ApiKeys from "./pages/ApiKeys";
import AuditLog from "./pages/AuditLog";
import System from "./pages/System";
import Dashboard from "./pages/Dashboard";
import ExportPage from "./pages/Export";
import Integrations from "./pages/Integrations";
import LeadSets from "./pages/LeadSets";
import Login from "./pages/Login";
import AutomationEditor from "./pages/marketing/AutomationEditor";
import EmailAccounts from "./pages/marketing/EmailAccounts";
import EmailTemplates from "./pages/marketing/EmailTemplates";
import MarketingAnalytics from "./pages/marketing/MarketingAnalytics";
import MarketingAutomations from "./pages/marketing/MarketingAutomations";
import MarketingInbox from "./pages/marketing/MarketingInbox";
import MarketingSettings from "./pages/marketing/MarketingSettings";
import MarketingTasks from "./pages/marketing/MarketingTasks";
import NotFound from "./pages/NotFound";
import Proxies from "./pages/Proxies";
import Results from "./pages/Results";
import ScheduleDetail from "./pages/ScheduleDetail";
import Schedules from "./pages/Schedules";
import Scraper from "./pages/Scraper";
import Settings from "./pages/Settings";
import Suppression from "./pages/Suppression";
import Team from "./pages/Team";
import Templates from "./pages/Templates";
import WebhookDeliveryLog from "./pages/WebhookDeliveryLog";

function LegacyRedirect({ to }: { to: string }) {
  const { search } = useLocation();
  return <Navigate to={`${to}${search}`} replace />;
}

function LegacyEditorRedirect() {
  const { id } = useParams<{ id: string }>();
  return <Navigate to={`/automations/${id}/editor`} replace />;
}

export default function App() {
  return (
    <Routes>
      {/* Outside the shell: no nav to show until there's a session. */}
      <Route path="/login" element={<Login />} />

      <Route
        element={
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        }
      >
        <Route path="/" element={<Dashboard />} />
        <Route path="/scraper" element={<Scraper />} />
        <Route path="/jobs/new" element={<Navigate to="/scraper" replace />} />
        <Route path="/categories" element={<Navigate to="/scraper" replace />} />
        <Route path="/locations" element={<Navigate to="/scraper" replace />} />
        <Route path="/templates" element={<Templates />} />
        <Route path="/schedules" element={<Schedules />} />
        <Route path="/schedules/:id" element={<ScheduleDetail />} />
        <Route path="/results/:jobId" element={<Results />} />
        <Route path="/results/:jobId/lead/:leadId" element={<Results />} />
        <Route path="/lead-sets" element={<LeadSets />} />
        <Route path="/lead-sets/:setId" element={<LeadSets />} />
        <Route path="/automations" element={<MarketingAutomations />} />
        <Route path="/automations/:id/editor" element={<AutomationEditor />} />
        <Route path="/automations/reports" element={<MarketingAnalytics />} />
        <Route path="/automations/inbox" element={<MarketingInbox />} />
        <Route path="/automations/tasks" element={<MarketingTasks />} />
        <Route path="/automations/accounts" element={<EmailAccounts />} />
        <Route path="/automations/templates" element={<EmailTemplates />} />
        <Route path="/automations/settings" element={<MarketingSettings />} />
        {/* Legacy /marketing/* redirects (preserves query strings for OAuth callbacks) */}
        <Route path="/marketing/automations" element={<LegacyRedirect to="/automations" />} />
        <Route path="/marketing/automations/:id/editor" element={<LegacyEditorRedirect />} />
        <Route path="/marketing/analytics" element={<LegacyRedirect to="/automations/reports" />} />
        <Route path="/marketing/inbox" element={<LegacyRedirect to="/automations/inbox" />} />
        <Route path="/marketing/tasks" element={<LegacyRedirect to="/automations/tasks" />} />
        <Route path="/marketing/accounts" element={<LegacyRedirect to="/automations/accounts" />} />
        <Route path="/marketing/templates" element={<LegacyRedirect to="/automations/templates" />} />
        <Route path="/marketing/settings" element={<LegacyRedirect to="/automations/settings" />} />
        <Route path="/export/:jobId" element={<ExportPage />} />
        <Route path="/suppression" element={<Suppression />} />
        <Route path="/proxies" element={<Proxies />} />
        <Route path="/integrations" element={<Integrations />} />
        <Route path="/integrations/webhooks/:id" element={<WebhookDeliveryLog />} />
        <Route path="/integrations/:provider" element={<Integrations />} />
        <Route path="/team" element={<Team />} />
        <Route path="/api-keys" element={<ApiKeys />} />
        <Route path="/audit" element={<AuditLog />} />
        <Route path="/system" element={<System />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/account" element={<Account />} />
      </Route>

      {/* Outside the shell, same as /login -- SCREENLIST.md §23. Previously
          a silent redirect to "/" instead of a real 404. */}
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
