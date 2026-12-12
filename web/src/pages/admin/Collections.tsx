import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api/client";
import type { Access, AdminUser, CollectionRow, Team } from "../../api/types";
import { Dialog } from "../../components/Dialog";
import { useTitle } from "../../title";
import { AdminGate, ErrorBox, Loading, message } from "./common";

type Level = "none" | "read" | "edit";

export function Collections() {
  useTitle("Collections");
  return <AdminGate title="Collections"><CollectionsPage /></AdminGate>;
}

function CollectionsPage() {
  const [rows, setRows] = useState<CollectionRow[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<CollectionRow | null>(null);

  const load = useCallback(async () => {
    try {
      setRows(await api<CollectionRow[]>("/collections"));
      setLoadError(null);
    } catch (e) {
      setLoadError(message(e, "Collections couldn't be loaded."));
    }
  }, []);
  useEffect(() => void load(), [load]);

  return (
    <div className="page-pad wide">
      <div className="pagehead">
        <h1>Collections</h1>
        <button className="btn primary" onClick={() => setCreating(true)}>Create a collection</button>
      </div>
      <p className="muted">A collection is a set of documents. Answers only use collections the person asking can read. Admins can always read every collection.</p>
      {notice && <p className="notice" role="status">{notice}</p>}
      {loadError && <ErrorBox text={loadError} onRetry={() => void load()} />}
      {!rows ? (
        !loadError && <Loading />
      ) : rows.length === 0 ? (
        <div className="emptybox"><b>No collections yet</b><p className="muted">Create a collection, then choose who can read and edit it.</p></div>
      ) : (
        <ul className="collist" aria-label="Collections">
          {rows.map((c) => (
            <li key={c.id} className="card2">
              <div className="pagehead">
                <h2>{c.name}</h2>
                <button className="btn" onClick={() => setEditing(c)} aria-label={`Manage access to ${c.name}`}>Manage access</button>
              </div>
              <p className={c.description ? undefined : "muted"}>{c.description || "No description."}</p>
            </li>
          ))}
        </ul>
      )}

      {creating && (
        <CreateDialog onClose={() => setCreating(false)} onCreated={async (c) => { setNotice(`Collection “${c.name}” created. Choose who can use it.`); await load(); setCreating(false); setEditing(c); }} />
      )}
      {editing && <AccessDialog collection={editing} onClose={() => setEditing(null)} onSaved={() => setNotice(`Access to “${editing.name}” saved.`)} />}
    </div>
  );
}

function CreateDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (c: CollectionRow) => Promise<void> }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const c = await api<CollectionRow>("/collections", { method: "POST", body: { name: name.trim(), description: description.trim() || null } });
      await onCreated(c);
    } catch (err) {
      setError(message(err, "The collection wasn't created."));
      setBusy(false);
    }
  }
  return (
    <Dialog title="Create a collection" onClose={onClose} actions={<><button className="btn" type="button" onClick={onClose}>Cancel</button><button className="btn primary" type="submit" form="col-form" disabled={busy || !name.trim()}>Create collection</button></>}>
      <form id="col-form" className="stack" onSubmit={(e) => void submit(e)}>
        {error && <p className="alert" role="alert">{error}</p>}
        <div><label className="lbl" htmlFor="col-name">Name</label><input id="col-name" className="field" value={name} maxLength={200} autoComplete="off" onChange={(e) => setName(e.target.value)} /></div>
        <div><label className="lbl" htmlFor="col-desc">Description (optional)</label><textarea id="col-desc" className="field" rows={3} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} /></div>
      </form>
    </Dialog>
  );
}

const levelOf = (a: Access, kind: "user_ids" | "team_ids", id: string): Level => (a.edit[kind].includes(id) ? "edit" : a.read[kind].includes(id) ? "read" : "none");

function AccessDialog({ collection, onClose, onSaved }: { collection: CollectionRow; onClose: () => void; onSaved: () => void }) {
  const [data, setData] = useState<{ users: AdminUser[]; teams: Team[] } | null>(null);
  const [levels, setLevels] = useState<Record<string, Level>>({});
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoadError(null);
    Promise.all([api<Access>(`/collections/${collection.id}/access`), api<AdminUser[]>("/admin/users"), api<Team[]>("/admin/teams")])
      .then(([a, users, teams]) => {
        if (!alive) return;
        setData({ users, teams });
        setLevels({
          ...Object.fromEntries(users.map((u) => [`u:${u.id}`, levelOf(a, "user_ids", u.id)])),
          ...Object.fromEntries(teams.map((t) => [`t:${t.id}`, levelOf(a, "team_ids", t.id)])),
        });
      })
      .catch((e) => alive && setLoadError(message(e, "The access list couldn't be loaded.")));
    return () => { alive = false; };
  }, [collection.id, tick]);

  async function save() {
    if (!data) return;
    setBusy(true);
    setError(null);
    const pick = (prefix: "u" | "t", ids: string[], level: Level) => ids.filter((id) => levels[`${prefix}:${id}`] === level);
    const users = data.users.map((u) => u.id);
    const teams = data.teams.map((t) => t.id);
    const body: Access = {
      read: { user_ids: pick("u", users, "read"), team_ids: pick("t", teams, "read") },
      edit: { user_ids: pick("u", users, "edit"), team_ids: pick("t", teams, "edit") },
    };
    try {
      await api(`/collections/${collection.id}/access`, { method: "PUT", body });
      onSaved();
      onClose();
    } catch (e) {
      setError(message(e, "The access wasn't saved."));
      setBusy(false);
    }
  }

  const row = (key: string, name: string, extra: string, readerRole: boolean) => (
    <div className="grant" key={key}>
      <label htmlFor={`g-${key}`}>{name} {extra && <span className="muted">{extra}</span>}</label>
      <select id={`g-${key}`} className="field narrow" value={levels[key] ?? "none"} onChange={(e) => setLevels((l) => ({ ...l, [key]: e.target.value as Level }))}>
        <option value="none">No access</option>
        <option value="read">Can read</option>
        <option value="edit">{readerRole ? "Can edit (reader role: read only)" : "Can edit"}</option>
      </select>
    </div>
  );

  return (
    <Dialog wide title={`Who can use ${collection.name}`} onClose={onClose}
      actions={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!data || busy} onClick={() => void save()}>Save access</button></>}>
      <p className="muted">Can read: can see the documents and get answers from them. Can edit: can also add, replace and remove documents, and includes reading. A person with the reader role can never edit, even with edit access. Someone who is in a team and also named directly gets the higher of the two.</p>
      {error && <p className="alert" role="alert">{error}</p>}
      {loadError && <ErrorBox text={loadError} onRetry={() => setTick((t) => t + 1)} />}
      {!data ? (
        !loadError && <Loading />
      ) : (
        <div className="accesslist">
          <h3>Teams</h3>
          {data.teams.length === 0 ? <p className="muted">No teams yet. Create one on the Users page.</p> : data.teams.map((t) => row(`t:${t.id}`, t.name, `${t.member_ids.length} ${t.member_ids.length === 1 ? "member" : "members"}`, false))}
          <h3>People</h3>
          {data.users.map((u) => row(`u:${u.id}`, u.name, `${u.email} · ${u.role}${u.disabled ? " · disabled" : ""}`, u.role === "reader"))}
        </div>
      )}
    </Dialog>
  );
}
