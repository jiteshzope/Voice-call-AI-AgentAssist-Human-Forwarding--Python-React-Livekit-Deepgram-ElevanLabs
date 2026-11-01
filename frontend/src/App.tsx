import { Navigate, Route, Routes } from "react-router";
import { RequireRole } from "./auth/RequireRole";
import type { Role } from "./auth/types";
import { Layout } from "./components/Layout";
import { RoleShell } from "./components/RoleShell";
import { HomePage } from "./pages/HomePage";
import { LoginPage } from "./pages/LoginPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";

const TITLES: Record<Role, string> = {
  admin: "Admin dashboard",
  business: "Business dashboard",
  receptionist: "Receptionist dashboard",
};

function RoleHome({ role }: { role: Role }) {
  return (
    <RequireRole role={role}>
      <RoleShell>
        <h1 className="text-2xl font-semibold">{TITLES[role]}</h1>
      </RoleShell>
    </RequireRole>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<HomePage />} />
        {(["admin", "business", "receptionist"] as Role[]).map((role) => [
          <Route key={`${role}-login`} path={`${role}/login`} element={<LoginPage role={role} />} />,
          <Route key={role} path={role} element={<RoleHome role={role} />} />,
        ])}
        <Route path="home" element={<Navigate to="/" replace />} />
        <Route path="*" element={<PlaceholderPage title="Page not found" />} />
      </Route>
    </Routes>
  );
}
