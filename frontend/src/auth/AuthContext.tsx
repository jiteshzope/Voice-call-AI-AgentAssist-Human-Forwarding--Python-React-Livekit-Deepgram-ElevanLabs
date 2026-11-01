import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { apiFetch, configureApi } from "../lib/api";
import type { LoginResponse, Role, SessionUser } from "./types";

const STORAGE_KEY = "voiceai.session";

interface StoredSession {
  token: string;
  user: SessionUser;
}

interface AuthContextValue {
  user: SessionUser | null;
  token: string | null;
  ready: boolean;
  login: (role: Role, email: string, password: string) => Promise<SessionUser>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function readStored(): StoredSession | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as StoredSession) : null;
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<StoredSession | null>(readStored);
  const [ready, setReady] = useState(false);
  const tokenRef = useRef<string | null>(session?.token ?? null);

  const logout = useCallback(() => {
    sessionStorage.removeItem(STORAGE_KEY);
    tokenRef.current = null;
    setSession(null);
  }, []);

  useEffect(() => {
    configureApi(() => tokenRef.current, logout);
  }, [logout]);

  // Validate a stored token once on load (it may have expired or been revoked by a password change).
  useEffect(() => {
    const stored = readStored();
    if (!stored) {
      setReady(true);
      return;
    }
    tokenRef.current = stored.token;
    apiFetch<SessionUser>("/api/auth/me")
      .then((user) => {
        const next = { token: stored.token, user };
        sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next));
        setSession(next);
      })
      .catch(() => logout())
      .finally(() => setReady(true));
  }, [logout]);

  const login = useCallback(async (role: Role, email: string, password: string) => {
    const data = await apiFetch<LoginResponse>("/api/auth/login", {
      body: { email, password, role },
      anonymous: true,
    });
    const next = { token: data.access_token, user: data.user };
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    tokenRef.current = next.token;
    setSession(next);
    return data.user;
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({ user: session?.user ?? null, token: session?.token ?? null, ready, login, logout }),
    [session, ready, login, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
