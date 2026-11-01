const env = import.meta.env;

export const API_BASE_URL: string = (env.VITE_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

/** WebSocket base URL; defaults to the API URL with ws(s):// */
export const WS_BASE_URL: string = (env.VITE_WS_BASE_URL ?? API_BASE_URL.replace(/^http/, "ws")).replace(/\/$/, "");

/** Dev-only convenience: prefill login forms with the seeded demo accounts. Must be false in production builds. */
export const DEMO_PREFILL: boolean = (env.VITE_DEMO_PREFILL ?? "true") === "true";
