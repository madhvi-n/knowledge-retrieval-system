import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api, ApiError } from "../api/client";
import type { SessionInfo } from "../api/types";
import { useAuth } from "../auth";
import { formatWhen } from "../format";
import { useTitle } from "../title";
import { passwordChecks } from "./SetPassword";

const fail = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong. Try again.");

function Password() {
  const { signedIn } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setDone(false);
    try {
      const r = await api<{ csrf_token: string }>("/auth/password", { method: "POST", body: { current_password: current, new_password: next } });
      await signedIn(r.csrf_token); // this device stays signed in; every other session ends
      setCurrent("");
      setNext("");
      setDone(true);
    } catch (err) {
      setError(fail(err));
    }
  }

  return (
    <section className="card2" aria-labelledby="a-password">
      <h2 id="a-password">Password</h2>
      <p className="muted">Changing your password signs you out everywhere else.</p>
      <form onSubmit={submit} className="stack">
        {error && <p className="alert" role="alert">{error}</p>}
        {done && <p className="notice" role="status">Your password was changed.</p>}
        <div><label className="lbl" htmlFor="cur">Current password</label><input id="cur" className="field" type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} /></div>
        <div>
          <label className="lbl" htmlFor="nw">New password</label>
          <input id="nw" className="field" type="password" autoComplete="new-password" required value={next} onChange={(e) => setNext(e.target.value)} aria-describedby="nw-rules" />
          <ul className="rules" id="nw-rules">{passwordChecks(next).map((c) => <li key={c.label} className={c.ok ? "ok" : ""}>{c.ok ? "✓ " : ""}{c.label}</li>)}</ul>
        </div>
        <button className="btn primary" style={{ justifySelf: "start" }} type="submit">Change password</button>
      </form>
    </section>
  );
}

function TwoStep() {
  const { me, refresh } = useAuth();
  const on = me?.user.totp_enabled ?? false;
  const [setup, setSetup] = useState<{ secret: string; qr: string } | null>(null);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setError(null);
    try {
      const r = await api<{ secret: string; otpauth_uri: string }>("/auth/totp/setup", { method: "POST" });
      const { toDataURL } = await import("qrcode");
      setSetup({ secret: r.secret, qr: await toDataURL(r.otpauth_uri, { margin: 1, width: 180 }) });
    } catch (e) {
      setError(fail(e));
    }
  }
  async function confirm(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api("/auth/totp/confirm", { method: "POST", body: { code: code.trim() } });
      setSetup(null);
      setCode("");
      await refresh();
    } catch (err) {
      setError(fail(err));
    }
  }
  async function turnOff(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api("/auth/totp", { method: "DELETE", body: { password } });
      setPassword("");
      setAsking(false);
      await refresh();
    } catch (err) {
      setError(fail(err));
    }
  }

  return (
    <section className="card2" aria-labelledby="a-2fa">
      <h2 id="a-2fa">Two-step codes</h2>
      <p className="muted">{on ? "Two-step codes are on. Signing in asks for a 6-digit code from your authenticator app." : "Add a 6-digit code from an authenticator app to your sign-in."}</p>
      {error && <p className="alert" role="alert">{error}</p>}
      {!on && !setup && <button className="btn" onClick={() => void start()}>Turn on two-step codes</button>}
      {setup && (
        <form onSubmit={confirm} className="stack">
          <p>Scan this with your authenticator app, then enter the code it shows.</p>
          <img src={setup.qr} alt="QR code to scan with your authenticator app" width={180} height={180} />
          <p className="muted">Can't scan it? Enter this key instead: <span className="mono">{setup.secret}</span></p>
          <div><label className="lbl" htmlFor="totp">6-digit code</label><input id="totp" className="field mono" inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="[0-9]{6}" required value={code} onChange={(e) => setCode(e.target.value)} /></div>
          <div style={{ display: "flex", gap: 8 }}><button className="btn primary" type="submit">Confirm and turn on</button><button className="btn" type="button" onClick={() => setSetup(null)}>Cancel</button></div>
        </form>
      )}
      {on && !asking && <button className="btn" onClick={() => setAsking(true)}>Turn off two-step codes</button>}
      {on && asking && (
        <form onSubmit={turnOff} className="stack">
          <div><label className="lbl" htmlFor="pw-off">Your password</label><input id="pw-off" className="field" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></div>
          <div style={{ display: "flex", gap: 8 }}><button className="btn primary" type="submit">Turn off</button><button className="btn" type="button" onClick={() => setAsking(false)}>Cancel</button></div>
        </form>
      )}
    </section>
  );
}

function Sessions() {
  const [list, setList] = useState<SessionInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api<SessionInfo[]>("/auth/sessions").then(setList).catch((e) => setError(fail(e))), []);
  useEffect(() => void load(), [load]);

  async function end(id: string) {
    setError(null);
    try {
      await api(`/auth/sessions/${id}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(fail(e));
    }
  }

  return (
    <section className="card2" aria-labelledby="a-sessions">
      <h2 id="a-sessions">Where you're signed in</h2>
      {error && <p className="alert" role="alert">{error}</p>}
      {list === null ? <p className="muted" role="status">Loading…</p> : (
        <ul className="history">
          {list.map((s) => (
            <li key={s.id}>
              <div>
                <b>{s.user_agent ? s.user_agent.slice(0, 60) : "Unknown device"}</b> {s.current && <span className="tag ok">This device</span>}
                <div className="muted">{s.ip ?? "Unknown address"} · last active {formatWhen(s.last_seen_at)} · signed in {formatWhen(s.created_at)}</div>
              </div>
              {!s.current && <button className="btn sm" onClick={() => void end(s.id)} aria-label={`End the session on ${s.user_agent?.slice(0, 40) ?? "an unknown device"}`}>Sign out</button>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function Account() {
  useTitle("Account");
  const { me } = useAuth();
  return (
    <div className="page-pad wide settings">
      <div className="pagehead"><h1>Account</h1></div>
      <p className="muted">{me?.user.name} · {me?.user.email}</p>
      <Password />
      <TwoStep />
      <Sessions />
    </div>
  );
}
