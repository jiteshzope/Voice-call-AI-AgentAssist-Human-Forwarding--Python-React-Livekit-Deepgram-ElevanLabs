import type { Role } from "../auth/types";

/**
 * Seeded demo credentials for prefilling login forms in development.
 * They come from `.env.development` only, so production builds (`vite build`) never contain them.
 */
export function getDemoCredentials(role: Role): { email: string; password: string } {
  const env = import.meta.env;
  if ((env.VITE_DEMO_PREFILL ?? "false") !== "true") return { email: "", password: "" };
  const raw: string | undefined = {
    admin: env.VITE_DEMO_ADMIN,
    business: env.VITE_DEMO_BUSINESS,
    receptionist: env.VITE_DEMO_RECEPTIONIST,
  }[role];
  if (!raw) return { email: "", password: "" };
  const idx = raw.indexOf(":");
  return idx < 0 ? { email: raw, password: "" } : { email: raw.slice(0, idx), password: raw.slice(idx + 1) };
}
