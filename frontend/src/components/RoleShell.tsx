import type { ReactNode } from "react";
import { NavLink, useNavigate } from "react-router";
import { useAuth } from "../auth/AuthContext";
import { ROLE_LABELS } from "../auth/types";

export interface ShellLink {
  to: string;
  label: string;
  end?: boolean;
}

/** Sub-header for role dashboards: section links, signed-in user and logout. */
export function RoleShell({ links = [], status, children }: { links?: ShellLink[]; status?: ReactNode; children: ReactNode }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  if (!user) return null;

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
        <nav aria-label="Section" className="flex flex-wrap gap-1">
          {links.map((link) => (
            <NavLink
              key={link.to}
              to={link.to}
              end={link.end}
              className={({ isActive }) =>
                `rounded-md px-3 py-1.5 text-sm ${isActive ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`
              }
            >
              {link.label}
            </NavLink>
          ))}
        </nav>
        <div className="flex items-center gap-3 text-sm">
          {status}
          <span className="text-slate-600">
            {user.full_name} <span className="text-slate-400">· {ROLE_LABELS[user.role]}</span>
          </span>
          <button
            type="button"
            className="btn-secondary px-3 py-1.5"
            onClick={() => {
              const role = user.role;
              logout();
              navigate(`/${role}/login`, { replace: true });
            }}
          >
            Log out
          </button>
        </div>
      </div>
      {children}
    </div>
  );
}
