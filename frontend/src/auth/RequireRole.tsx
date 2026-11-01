import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { useAuth } from "./AuthContext";
import type { Role } from "./types";

export function RequireRole({ role, children }: { role: Role; children: ReactNode }) {
  const { user, ready } = useAuth();
  const location = useLocation();

  if (!ready) {
    return <p className="text-slate-500">Loading…</p>;
  }
  if (!user) {
    return <Navigate to={`/${role}/login`} replace state={{ from: location.pathname }} />;
  }
  if (user.role !== role) {
    return <Navigate to={`/${user.role}`} replace />;
  }
  return <>{children}</>;
}
