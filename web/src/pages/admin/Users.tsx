import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api/client";
import type { AdminUser, Role, SetupLink, Team } from "../../api/types";
import { Dialog } from "../../components/Dialog";
import { formatWhen } from "../../format";
import { useTitle } from "../../title";
import { AdminGate, ErrorBox, LinkDialog, Loading, message, TableWrap } from "./common";

const ROLES: { id: Role; label: string; help: string }[] = [
  { id: "reader", label: "Reader", help: "Can ask questions and read documents they have access to." },
  { id: "editor", label: "Editor", help: "Can also add and change documents in collections they can edit." },
  { id: "admin", label: "Admin", help: "Can do everything, including manage people and settings." },
];
const roleLabel = (r: Role) => ROLES.find((x) => x.id === r)?.label ?? r;

type Modal =
  | { kind: "invite" }
  | { kind: "link"; title: string; who: string; path: string }
  | { kind: "reset"; user: AdminUser }
  | { kind: "newteam" }
  | { kind: "rename"; team: Team }
  | { kind: "members"; team: Team }
  | { kind: "delteam"; team: Team };

export function Users() {
  useTitle("Users");
  return <AdminGate title="Users"><UsersPage /></AdminGate>;
}

function UsersPage() {
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [teams, setTeams] = useState<Team[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [modal, setModal] = useState<Modal | null>(null);

  const load = useCallback(async () => {
    try {
      const [u, t] = await Promise.all([api<AdminUser[]>("/admin/users"), api<Team[]>("/admin/teams")]);
      setUsers(u);
      setTeams(t);
      setLoadError(null);
    } catch (e) {
      setLoadError(message(e, "People and teams couldn't be loaded."));
    }
  }, []);
  useEffect(() => void load(), [load]);

  /** Run a change; show the server's reason if it refuses; reload either way. */
  async function act(run: () => Promise<unknown>, done: string, fail: string) {
    setError(null);
    setNotice(null);
    try {
      await run();
      setNotice(done);
    } catch (e) {
      setError(message(e, fail));
    }
    await load();
  }

  const teamNames = (u: AdminUser) => (teams ?? []).filter((t) => u.team_ids.includes(t.id)).map((t) => t.name);

  return (
    <div className="page-pad wide">
      <div className="pagehead">
        <h1>Users</h1>
        <button className="btn primary" onClick={() => setModal({ kind: "invite" })}>Invite a user</button>
      </div>
      <p className="muted">Invite people, choose what they can do, and group them into teams. Changing someone's role or disabling them signs them out everywhere.</p>
      {error && <p className="alert" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}
      {loadError && <ErrorBox text={loadError} onRetry={() => void load()} />}

      {!users || !teams ? (
        !loadError && <Loading />
      ) : (
        <>
          <section aria-labelledby="h-people" className="stack">
            <h2 id="h-people">People</h2>
            {users.length === 0 ? (
              <div className="emptybox"><b>No users yet</b><p className="muted">Invite the first person to get started.</p></div>
            ) : (
              <TableWrap label="People">
                <table className="table">
                  <thead>
                    <tr><th>Name</th><th>Role</th><th>Teams</th><th>Two-step sign-in</th><th>Last signed in</th><th>State</th><th><span className="sr-only">Actions</span></th></tr>
                  </thead>
                  <tbody>
                    {users.map((u) => (
                      <tr key={u.id}>
                        <td><b>{u.name}</b><br /><span className="muted">{u.email}</span></td>
                        <td>
                          <select className="field narrow" aria-label={`Role for ${u.name}`} value={u.role}
                            onChange={(e) => void act(() => api(`/admin/users/${u.id}`, { method: "PATCH", body: { role: e.target.value } }), `${u.name} is now ${roleLabel(e.target.value as Role).toLowerCase()}.`, "The role wasn't changed.")}>
                            {ROLES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
                          </select>
                        </td>
                        <td>{teamNames(u).length ? teamNames(u).map((n) => <span key={n} className="tag">{n}</span>) : <span className="muted">None</span>}</td>
                        <td>{u.totp_enabled ? <span className="tag ok">On</span> : <span className="tag">Off</span>}</td>
                        <td>{u.last_login_at ? formatWhen(u.last_login_at) : <span className="muted">Never</span>}</td>
                        <td>{u.disabled ? <span className="tag fail">Disabled</span> : u.last_login_at ? <span className="tag ok">Active</span> : <span className="tag">Invited</span>}</td>
                        <td className="actions">
                          <button className="btn sm" onClick={() => void act(() => api(`/admin/users/${u.id}`, { method: "PATCH", body: { disabled: !u.disabled } }), u.disabled ? `${u.name} can sign in again.` : `${u.name} is disabled and has been signed out.`, "The account wasn't changed.")} aria-label={`${u.disabled ? "Enable" : "Disable"} ${u.name}`}>{u.disabled ? "Enable" : "Disable"}</button>{" "}
                          <button className="btn sm" onClick={() => setModal({ kind: "reset", user: u })} aria-label={`Reset password for ${u.name}`}>Reset password</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableWrap>
            )}
            <details className="explain">
              <summary>What each role can do</summary>
              <ul>{ROLES.map((r) => <li key={r.id}><b>{r.label}.</b> {r.help}</li>)}</ul>
            </details>
          </section>

          <section aria-labelledby="h-teams" className="stack">
            <div className="pagehead">
              <h2 id="h-teams">Teams</h2>
              <button className="btn" onClick={() => setModal({ kind: "newteam" })}>Create a team</button>
            </div>
            <p className="muted">A team is a group of people. Give a team access to a collection instead of choosing people one by one.</p>
            {teams.length === 0 ? (
              <div className="emptybox"><b>No teams yet</b><p className="muted">Create a team to give a group of people access together.</p></div>
            ) : (
              <TableWrap label="Teams">
                <table className="table">
                  <thead><tr><th>Team</th><th>Members</th><th><span className="sr-only">Actions</span></th></tr></thead>
                  <tbody>
                    {teams.map((t) => {
                      const names = users.filter((u) => t.member_ids.includes(u.id)).map((u) => u.name);
                      return (
                        <tr key={t.id}>
                          <td><b>{t.name}</b></td>
                          <td>{names.length ? names.join(", ") : <span className="muted">No members</span>}</td>
                          <td className="actions">
                            <button className="btn sm" onClick={() => setModal({ kind: "members", team: t })} aria-label={`Change members of ${t.name}`}>Members</button>{" "}
                            <button className="btn sm" onClick={() => setModal({ kind: "rename", team: t })} aria-label={`Rename ${t.name}`}>Rename</button>{" "}
                            <button className="btn sm" onClick={() => setModal({ kind: "delteam", team: t })} aria-label={`Delete ${t.name}`}>Delete</button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </TableWrap>
            )}
          </section>
        </>
      )}

      {modal?.kind === "invite" && (
        <InviteDialog onClose={() => setModal(null)} onDone={(u, path) => { setModal({ kind: "link", title: "Invitation ready", who: u.name, path }); void load(); }} />
      )}
      {modal?.kind === "link" && <LinkDialog title={modal.title} who={modal.who} path={modal.path} onClose={() => setModal(null)} />}
      {modal?.kind === "reset" && (
        <Dialog
          title={`Reset password for ${modal.user.name}?`}
          onClose={() => setModal(null)}
          actions={
            <>
              <button className="btn" onClick={() => setModal(null)}>Cancel</button>
              <button className="btn primary" onClick={() => {
                const u = modal.user;
                setModal(null);
                setError(null);
                setNotice(null);
                api<SetupLink>(`/admin/users/${u.id}/reset-password`, { method: "POST" })
                  .then((r) => setModal({ kind: "link", title: "Password reset", who: u.name, path: r.setup_link }))
                  .catch((e) => setError(message(e, "The password wasn't reset.")));
              }}>Reset password</button>
            </>
          }
        >
          <p>Their current password stops working and they are signed out everywhere. You will get a one-time link to give them so they can choose a new one.</p>
        </Dialog>
      )}
      {modal?.kind === "newteam" && (
        <TeamNameDialog title="Create a team" submit="Create team" initial="" onClose={() => setModal(null)}
          save={async (name) => { await api("/admin/teams", { method: "POST", body: { name } }); setNotice(`Team “${name}” created.`); await load(); }} />
      )}
      {modal?.kind === "rename" && (
        <TeamNameDialog title={`Rename ${modal.team.name}`} submit="Save name" initial={modal.team.name} onClose={() => setModal(null)}
          save={async (name) => { await api(`/admin/teams/${modal.team.id}`, { method: "PATCH", body: { name } }); setNotice(`Team renamed to “${name}”.`); await load(); }} />
      )}
      {modal?.kind === "members" && users && (
        <MembersDialog team={modal.team} users={users} onClose={() => setModal(null)}
          save={async (ids) => { await api(`/admin/teams/${modal.team.id}`, { method: "PATCH", body: { member_ids: ids } }); setNotice(`Members of “${modal.team.name}” saved.`); await load(); }} />
      )}
      {modal?.kind === "delteam" && (
        <Dialog
          title={`Delete ${modal.team.name}?`}
          onClose={() => setModal(null)}
          actions={
            <>
              <button className="btn" onClick={() => setModal(null)}>Cancel</button>
              <button className="btn primary" onClick={() => { const t = modal.team; setModal(null); void act(() => api(`/admin/teams/${t.id}`, { method: "DELETE" }), `Team “${t.name}” deleted.`, "The team wasn't deleted."); }}>Delete team</button>
            </>
          }
        >
          <p>The team and any access it was given to collections are removed. The people in it stay, and keep any access they were given directly.</p>
        </Dialog>
      )}
    </div>
  );
}

function InviteDialog({ onClose, onDone }: { onClose: () => void; onDone: (u: AdminUser, path: string) => void }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("reader");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ user: AdminUser } & SetupLink>("/admin/users", { method: "POST", body: { email: email.trim(), name: name.trim(), role } });
      onDone(r.user, r.setup_link);
    } catch (err) {
      setError(message(err, "The invitation wasn't created."));
      setBusy(false);
    }
  }
  return (
    <Dialog
      title="Invite a user"
      onClose={onClose}
      actions={
        <>
          <button className="btn" type="button" onClick={onClose}>Cancel</button>
          <button className="btn primary" type="submit" form="invite-form" disabled={busy || !email.trim() || !name.trim()}>Create invitation</button>
        </>
      }
    >
      <form id="invite-form" className="stack" onSubmit={(e) => void submit(e)}>
        <p className="muted">We don't send email. You get a one-time link to give to the person yourself.</p>
        {error && <p className="alert" role="alert">{error}</p>}
        <div><label className="lbl" htmlFor="inv-name">Name</label><input id="inv-name" className="field" value={name} maxLength={200} autoComplete="off" onChange={(e) => setName(e.target.value)} /></div>
        <div><label className="lbl" htmlFor="inv-email">Email</label><input id="inv-email" className="field" type="email" value={email} autoComplete="off" onChange={(e) => setEmail(e.target.value)} /></div>
        <div>
          <label className="lbl" htmlFor="inv-role">Role</label>
          <select id="inv-role" className="field" value={role} onChange={(e) => setRole(e.target.value as Role)}>{ROLES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}</select>
          <p className="muted hint">{ROLES.find((r) => r.id === role)?.help}</p>
        </div>
      </form>
    </Dialog>
  );
}

function TeamNameDialog({ title, submit, initial, onClose, save }: { title: string; submit: string; initial: string; onClose: () => void; save: (name: string) => Promise<void> }) {
  const [name, setName] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function go(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await save(name.trim());
      onClose();
    } catch (err) {
      setError(message(err, "The team wasn't saved."));
      setBusy(false);
    }
  }
  return (
    <Dialog title={title} onClose={onClose} actions={<><button className="btn" type="button" onClick={onClose}>Cancel</button><button className="btn primary" type="submit" form="team-form" disabled={busy || !name.trim()}>{submit}</button></>}>
      <form id="team-form" className="stack" onSubmit={(e) => void go(e)}>
        {error && <p className="alert" role="alert">{error}</p>}
        <div><label className="lbl" htmlFor="team-name">Team name</label><input id="team-name" className="field" value={name} maxLength={200} autoComplete="off" onChange={(e) => setName(e.target.value)} /></div>
      </form>
    </Dialog>
  );
}

function MembersDialog({ team, users, onClose, save }: { team: Team; users: AdminUser[]; onClose: () => void; save: (ids: string[]) => Promise<void> }) {
  const [ids, setIds] = useState<string[]>(team.member_ids);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true);
    setError(null);
    try {
      await save(ids);
      onClose();
    } catch (err) {
      setError(message(err, "The members weren't saved."));
      setBusy(false);
    }
  }
  const toggle = (id: string, on: boolean) => setIds((all) => (on ? [...all, id] : all.filter((x) => x !== id)));
  return (
    <Dialog title={`Members of ${team.name}`} onClose={onClose} actions={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy} onClick={() => void go()}>Save members</button></>}>
      {error && <p className="alert" role="alert">{error}</p>}
      <fieldset className="checks">
        <legend className="muted">Tick everyone who belongs to this team.</legend>
        {users.map((u) => (
          <label key={u.id}><input type="checkbox" checked={ids.includes(u.id)} onChange={(e) => toggle(u.id, e.target.checked)} /> {u.name} <span className="muted">{u.email}{u.disabled ? " · disabled" : ""}</span></label>
        ))}
      </fieldset>
    </Dialog>
  );
}
