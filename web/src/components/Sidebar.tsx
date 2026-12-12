import {
  IconClipboardCheck,
  IconCoin,
  IconFiles,
  IconFolders,
  IconLogout,
  IconMessage,
  IconMoon,
  IconSettings,
  IconSun,
  IconUsers,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { NavLink } from "react-router-dom";

import { api } from "../api/client";
import type { Status } from "../api/types";
import { useAuth } from "../auth";
import { applyTheme, getTheme, type ThemeChoice } from "../theme";
import { usePrivacy } from "../privacy";

const ICON = { size: 18, stroke: 1.5 };

function StatusBlock() {
  const [status, setStatus] = useState<Status | null>(null);
  const [down, setDown] = useState(false);

  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const s = await api<Status>("/status");
        if (alive) {
          setStatus(s);
          setDown(false);
        }
      } catch {
        if (alive) setDown(true);
      }
    }
    void load();
    const t = setInterval(load, 15000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const label = down ? "Server not reachable" : status ? { ready: "Index ready", indexing: "Indexing", empty: "Index empty" }[status.state] : "Checking…";
  const kind = down ? "down" : status?.state ?? "";
  return (
    <div className="status" aria-label="Index status">
      <div className="row"><span className={`dot ${kind}`} aria-hidden="true" /> <span>{label}</span></div>
      {status && !down && (
        <>
          <span className="muted">{status.passages.toLocaleString()} passages · {status.documents.toLocaleString()} documents</span>
          <span className="muted mono" title="Finds passages">{status.embedding_model}</span>
          <span className="muted mono" title="Writes answers">{status.answer_model}</span>
        </>
      )}
    </div>
  );
}

export function Sidebar({ documents }: { documents: number | null }) {
  const { me, signOut } = useAuth();
  const [theme, setTheme] = useState<ThemeChoice>(getTheme);
  const admin = me?.user.role === "admin";
  const analyticsOn = usePrivacy().analytics !== null;

  function nextTheme() {
    const dark = document.documentElement.getAttribute("data-theme") === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
    const choice: ThemeChoice = dark ? "light" : "dark";
    applyTheme(choice);
    setTheme(choice);
  }
  const isDark = document.documentElement.getAttribute("data-theme") === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);

  return (
    <aside className="sidebar" id="sidebar" aria-label="Sidebar">
      <div className="brand">
        <b>Retriv</b>
        <span>Knowledge retrieval</span>
      </div>
      <nav className="nav" aria-label="Main">
        <NavLink to="/ask"><IconMessage {...ICON} aria-hidden="true" /> Ask</NavLink>
        <NavLink to="/documents"><IconFiles {...ICON} aria-hidden="true" /> Documents{documents !== null && <span className="count">{documents}</span>}</NavLink>
        <NavLink to="/settings"><IconSettings {...ICON} aria-hidden="true" /> Settings</NavLink>
        {admin && (
          <>
            <div className="group">Admin</div>
            <NavLink to="/users"><IconUsers {...ICON} aria-hidden="true" /> Users</NavLink>
            <NavLink to="/collections"><IconFolders {...ICON} aria-hidden="true" /> Collections</NavLink>
            <NavLink to="/quality"><IconClipboardCheck {...ICON} aria-hidden="true" /> Quality</NavLink>
            <NavLink to="/usage"><IconCoin {...ICON} aria-hidden="true" /> Usage</NavLink>
            <NavLink to="/audit"><IconClipboardCheck {...ICON} aria-hidden="true" /> Audit</NavLink>
          </>
        )}
      </nav>
      <div className="spacer" />
      <StatusBlock />
      <NavLink className="footlink" to="/cookies">{analyticsOn ? "Cookie settings" : "Cookie policy"}</NavLink>
      <div className="me">
        <NavLink className="who" to="/account" title="Your account">
          <b>{me?.user.name}</b>
          <span>{me?.user.role}</span>
        </NavLink>
        <button className="btn ghost icon" onClick={nextTheme} aria-label={isDark ? "Switch to light theme" : "Switch to dark theme"} title={isDark ? "Light theme" : "Dark theme"}>
          {isDark ? <IconSun size={16} stroke={1.5} /> : <IconMoon size={16} stroke={1.5} />}
        </button>
        <button className="btn ghost icon" onClick={() => void signOut()} aria-label="Sign out" title="Sign out">
          <IconLogout size={16} stroke={1.5} />
        </button>
      </div>
    </aside>
  );
}
