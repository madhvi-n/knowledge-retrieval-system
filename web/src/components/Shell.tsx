import { IconMenu2 } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Navigate, Outlet, useLocation } from "react-router-dom";

import { api } from "../api/client";
import type { Status } from "../api/types";
import { useAuth } from "../auth";
import { Sidebar } from "./Sidebar";
import { StandInNotice } from "./StandInNotice";

/** Signed-in frame: sidebar on wide screens, a menu button on narrow ones. */
export function Shell() {
  const { me, loading } = useAuth();
  const [open, setOpen] = useState(false);
  const [documents, setDocuments] = useState<number | null>(null);
  const { pathname } = useLocation();

  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!me) return;
    api<Status>("/status").then((s) => setDocuments(s.documents)).catch(() => setDocuments(null));
  }, [me, pathname]);

  if (loading) return <div className="centered muted" role="status">Loading…</div>;
  if (!me) return <Navigate to="/login" replace />;
  if (me.user.must_change_password) return <Navigate to="/set-password" replace />;

  return (
    <div className={`app${open ? " menu-open" : ""}`}>
      <Sidebar documents={documents} />
      <button className="scrim" aria-label="Close menu" onClick={() => setOpen(false)} />
      <div className="sheet-page">
        <StandInNotice />
        <div className="topbar">
          <button className="btn ghost icon" aria-label="Open menu" aria-expanded={open} aria-controls="sidebar" onClick={() => setOpen(true)}>
            <IconMenu2 size={18} stroke={1.5} />
          </button>
          <b>Retriv</b>
        </div>
        <Outlet />
      </div>
    </div>
  );
}
