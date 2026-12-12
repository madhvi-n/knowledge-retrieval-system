import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { api } from "./api/client";
import { configure, type AnalyticsConfig } from "./analytics";

interface PublicConfig {
  analytics: AnalyticsConfig | null;
  organisation: string | null;
  contact: string | null;
}

const OFF: PublicConfig = { analytics: null, organisation: null, contact: null };
const Context = createContext<PublicConfig>(OFF);

/** Reads what the sign-in and cookie pages need before anyone is signed in, and hands analytics its settings. */
export function PrivacyProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<PublicConfig>(OFF);
  useEffect(() => {
    let alive = true;
    api<PublicConfig>("/public-config")
      .then((c) => {
        if (!alive) return;
        setConfig(c);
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
