import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, ApiError, SESSION_ENDED, setCsrf, setUnauthorizedHandler } from "./api/client";
import type { Me } from "./api/types";

interface AuthState {
  me: Me | null;
  loading: boolean;
  notice: string | null; // shown on the sign-in page, e.g. "Your session ended. Sign in again."
  refresh: () => Promise<void>;
  signedIn: (csrf: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await api<Me>("/me");
      setCsrf(next.csrf_token);
      setMe(next);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setMe(null);
      else if (!(e instanceof ApiError)) throw e;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler((message) => {
      setMe(null);
      if (message === SESSION_ENDED) setNotice(SESSION_ENDED);
    });
    void refresh();
  }, [refresh]);

  const value = useMemo<AuthState>(
    () => ({
      me,
      loading,
      notice,
      refresh,
      signedIn: async (csrf) => {
        setCsrf(csrf);
        setNotice(null);
        await refresh();
      },
      signOut: async () => {
        try {
          await api("/auth/logout", { method: "POST" });
        } finally {
          setNotice(null);
          setMe(null);
        }
      },
    }),
    [me, loading, notice, refresh],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
