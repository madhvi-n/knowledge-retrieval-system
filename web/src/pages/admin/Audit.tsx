import { useCallback, useEffect, useState } from "react";

import { api } from "../../api/client";
import type { AdminUser, AuditItem, AuditPage } from "../../api/types";
import { formatWhen } from "../../format";
import { useTitle } from "../../title";
import { AdminGate, ErrorBox, humanize, Loading, message, TableWrap } from "./common";

export function Audit() {
  useTitle("Audit");
  return <AdminGate title="Audit"><AuditPageView /></AdminGate>;
}

/** A calendar day from a date input, as the start or end of that day in the viewer's time zone. */
export function dayBound(date: string, end: boolean): string {
  const [y, m, d] = date.split("-").map(Number);
  return (end ? new Date(y, m - 1, d, 23, 59, 59, 999) : new Date(y, m - 1, d, 0, 0, 0, 0)).toISOString();
}

function AuditPageView() {
  const [action, setAction] = useState("");
  const [userId, setUserId] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [actions, setActions] = useState<string[]>([]);
  const [items, setItems] = useState<AuditItem[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    api<AdminUser[]>("/admin/users").then(setUsers).catch(() => setUsers([])); // the filter still works without names
  }, []);

  const query = useCallback((before?: string) => {
    const p = new URLSearchParams({ limit: "50" });
    if (action) p.set("action", action);
    if (userId) p.set("user_id", userId);
    if (since) p.set("since", dayBound(since, false));
    if (until) p.set("until", dayBound(until, true));
    if (before) p.set("before", before);
    return `/admin/audit?${p}`;
  }, [action, userId, since, until]);

  useEffect(() => {
    let alive = true;
    setItems(null);
    setError(null);
    setMoreError(null);
    api<AuditPage>(query())
      .then((r) => {
        if (!alive) return;
        setItems(r.items);
        setNext(r.next_before);
        setActions((old) => [...new Set([...old, ...r.actions])].sort());
      })
      .catch((e) => alive && setError(message(e, "The audit log couldn't be loaded.")));
    return () => { alive = false; };
  }, [query, tick]);

  async function loadMore() {
    if (!next) return;
    setMore(true);
    setMoreError(null);
    try {
      const r = await api<AuditPage>(query(next));
      setItems((old) => [...(old ?? []), ...r.items]);
      setNext(r.next_before);
    } catch (e) {
      setMoreError(message(e, "More entries couldn't be loaded."));
    }
    setMore(false);
  }

  const filtered = !!(action || userId || since || until);
  const clear = () => { setAction(""); setUserId(""); setSince(""); setUntil(""); };

  return (
    <div className="page-pad wide">
      <h1>Audit</h1>
      <p className="muted">A record of who did what: sign-ins, changes to people and access, and changes to documents and settings. Newest first.</p>
      <div className="filters" role="group" aria-label="Filters">
        <label>Action <select aria-label="Action" className="field" value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">All actions</option>
          {actions.map((a) => <option key={a} value={a}>{humanize(a)}</option>)}
        </select></label>
        <label>Person <select aria-label="Person" className="field" value={userId} onChange={(e) => setUserId(e.target.value)}>
          <option value="">Everyone</option>
          {users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
        </select></label>
        <label>From <input aria-label="From" className="field" type="date" value={since} max={until || undefined} onChange={(e) => setSince(e.target.value)} /></label>
        <label>To <input aria-label="To" className="field" type="date" value={until} min={since || undefined} onChange={(e) => setUntil(e.target.value)} /></label>
        {filtered && <button className="btn" onClick={clear}>Clear filters</button>}
      </div>
      {error && <ErrorBox text={error} onRetry={() => setTick((t) => t + 1)} />}
      {!items ? (
        !error && <Loading />
      ) : items.length === 0 ? (
        <div className="emptybox"><b>{filtered ? "Nothing matches these filters" : "Nothing has been recorded yet"}</b><p className="muted">{filtered ? "Try a wider date range or fewer filters." : "Actions will appear here as people use the app."}</p></div>
      ) : (
        <>
          <TableWrap label="Audit log">
            <table className="table audit">
              <caption className="sr-only">Audit log, newest first</caption>
              <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Target</th><th>Details</th><th>Address</th></tr></thead>
              <tbody>
                {items.map((i) => (
                  <tr key={i.id}>
                    <td title={new Date(i.when).toLocaleString()}>{formatWhen(i.when)}</td>
                    <td>{i.user ? <><b>{i.user.name}</b><br /><span className="muted">{i.user.email}</span></> : <span className="muted">System</span>}</td>
                    <td>{humanize(i.action)}</td>
                    <td>{i.target_type ? <>{humanize(i.target_type)}{i.target_id && <><br /><span className="muted mono">{i.target_id}</span></>}</> : <span className="muted">–</span>}</td>
                    <td>{i.details && Object.keys(i.details).length ? <details><summary>Show details</summary><pre className="json">{JSON.stringify(i.details, null, 2)}</pre></details> : <span className="muted">–</span>}</td>
                    <td className="mono">{i.ip ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
          {moreError && <p className="alert" role="alert">{moreError}</p>}
          {next ? (
            <div><button className="btn" disabled={more} onClick={() => void loadMore()}>{more ? "Loading…" : "Load more"}</button></div>
          ) : (
            <p className="muted">That's everything.</p>
          )}
        </>
      )}
    </div>
  );
}
