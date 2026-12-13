import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { api } from "./api/client";
import { configure, type AnalyticsConfig } from "./analytics";
import { setPolicyVersion } from "./consent";

interface PublicConfig {
  analytics: AnalyticsConfig | null;
  organisation: string | null;
  contact: string | null;
  policy: { version: number; updated: string | null };
  uploads: { max_files: number; max_mb: number; supported: string };
  /** True when this production deployment answers with the offline stand-in instead of a real model. */
  stand_in_model: boolean;
}

const OFF: PublicConfig = { analytics: null, organisation: null, contact: null, policy: { version: 0, updated: null }, uploads: { max_files: 0, max_mb: 0, supported: "" }, stand_in_model: false };
const Context = createContext<PublicConfig>(OFF);

/** Reads what the sign-in and cookie pages need before anyone is signed in, and hands analytics its settings. */
export function PrivacyProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<PublicConfig>(OFF);
  useEffect(() => {
    let alive = true;
    api<PublicConfig>("/public-config")
      .then((c) => {
        if (!alive) return;
        const merged = { ...OFF, ...c };
        setConfig(merged);
        setPolicyVersion(merged.policy.version);
        configure(c.analytics);
      })
      .catch(() => configure(null)); // no configuration means no analytics and no banner
    return () => {
      alive = false;
    };
  }, []);
  return <Context.Provider value={config}>{children}</Context.Provider>;
}

export const usePrivacy = () => useContext(Context);
