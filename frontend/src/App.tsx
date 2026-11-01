import { Navigate, Outlet, Route, Routes, useParams } from "react-router";
import { RequireRole } from "./auth/RequireRole";
import type { Role } from "./auth/types";
import { KnowledgeSearch } from "./components/KnowledgeSearch";
import { Layout } from "./components/Layout";
import { RoleShell } from "./components/RoleShell";
import { ConnectionIndicator } from "./realtime/RealtimeProvider";
import { useRealtimeStatus } from "./realtime/useRealtimeEvent";
import { IncomingCallOverlay } from "./receptionist/IncomingCallOverlay";
import { LiveCallPanel } from "./receptionist/LiveCallPanel";
import { ReceptionistCallProvider, useReceptionistCall } from "./receptionist/ReceptionistCallContext";
import { AdminDashboard } from "./pages/admin/AdminDashboard";
import { AppointmentsPage } from "./pages/business/AppointmentsPage";
import { DocumentsPage } from "./pages/business/DocumentsPage";
import { SettingsPage } from "./pages/business/SettingsPage";
import { HomePage } from "./pages/HomePage";
import { LoginPage } from "./pages/LoginPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";
import { BusinessWorkspace } from "./pages/receptionist/BusinessWorkspace";
import { ChangePasswordPage } from "./pages/receptionist/ChangePasswordPage";
import { ReceptionistHome } from "./pages/receptionist/ReceptionistHome";

function LiveIndicator() {
  return <ConnectionIndicator status={useRealtimeStatus()} />;
}

function BusinessArea() {
  return (
    <RequireRole role="business">
      <RoleShell
        status={<LiveIndicator />}
        links={[
          { to: "/business", label: "Appointments", end: true },
          { to: "/business/documents", label: "Knowledge base" },
          { to: "/business/settings", label: "Settings" },
        ]}
      >
        <Outlet />
      </RoleShell>
    </RequireRole>
  );
}

function ReceptionistArea() {
  return (
    <RequireRole role="receptionist">
      <ReceptionistCallProvider>
        <IncomingCallOverlay />
        <RoleShell
        status={<LiveIndicator />}
        links={[
          { to: "/receptionist", label: "Dashboard", end: true },
          { to: "/receptionist/password", label: "Change password" },
        ]}
      >
        <Outlet />
        </RoleShell>
      </ReceptionistCallProvider>
    </RequireRole>
  );
}

function WorkspaceWithSearch() {
  const { businessId } = useParams<{ businessId: string }>();
  const { active } = useReceptionistCall();
  const call = active && active.businessId === businessId ? active : null;
  const defaults = call
    ? {
        customer_name: call.context.customer_name ?? "",
        customer_email: call.context.customer_email ?? "",
        customer_phone: call.context.customer_phone ?? call.context.customer_phone_number,
        preferred_language: call.context.preferred_language,
      }
    : undefined;
  return (
    <BusinessWorkspace bookingDefaults={defaults} callId={call?.callId ?? null}>
      {call && <LiveCallPanel />}
      {businessId && <KnowledgeSearch businessId={businessId} />}
    </BusinessWorkspace>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<HomePage />} />
        {(["admin", "business", "receptionist"] as Role[]).map((role) => (
          <Route key={`${role}-login`} path={`${role}/login`} element={<LoginPage role={role} />} />
        ))}
        <Route
          path="admin"
          element={
            <RequireRole role="admin">
              <AdminDashboard />
            </RequireRole>
          }
        />
        <Route path="business" element={<BusinessArea />}>
          <Route index element={<AppointmentsPage />} />
          <Route path="documents" element={<DocumentsPage />} />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
        <Route path="receptionist" element={<ReceptionistArea />}>
          <Route index element={<ReceptionistHome />} />
          <Route path="businesses/:businessId" element={<WorkspaceWithSearch />} />
          <Route path="password" element={<ChangePasswordPage />} />
        </Route>
        <Route path="home" element={<Navigate to="/" replace />} />
        <Route path="*" element={<PlaceholderPage title="Page not found" />} />
      </Route>
    </Routes>
  );
}
