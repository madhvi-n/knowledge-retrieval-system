import { useState, type FormEvent } from "react";
import { Navigate } from "react-router-dom";

import { api, ApiError } from "../api/client";
import { useAuth } from "../auth";
import { useTitle } from "../title";

/** Mirrors the server's rules so people see what is missing while they type; the server has the final say. */
export function passwordChecks(password: string): { label: string; ok: boolean }[] {
  return [
    { label: "At least 12 characters", ok: password.length >= 12 },
    { label: "Not a common password", ok: password.length > 0 && !/^(password|12345678|qwerty|letmein)/i.test(password) },
  ];
}

export function SetPassword() {
  useTitle("Set your password");
  const { me, signedIn } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!me) return <Navigate to="/login" replace />;
  if (!me.user.must_change_password) return <Navigate to="/ask" replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ csrf_token: string }>("/auth/password", {
        method: "POST",
        body: { current_password: current, new_password: next },
      });
      await signedIn(r.csrf_token);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="centered">
      <div className="card">
        <div>
          <h1>Set your password</h1>
          <p className="muted">Choose a new password to continue.</p>
        </div>
        <form onSubmit={submit}>
          {error && <p className="alert" role="alert">{error}</p>}
          <div>
            <label className="lbl" htmlFor="current">Current password</label>
            <input id="current" className="field" type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} />
          </div>
          <div>
            <label className="lbl" htmlFor="new">New password</label>
            <input id="new" className="field" type="password" autoComplete="new-password" required value={next} onChange={(e) => setNext(e.target.value)} aria-describedby="rules" />
            <ul className="rules" id="rules">
              {passwordChecks(next).map((c) => (
                <li key={c.label} className={c.ok ? "ok" : ""}>{c.ok ? "✓ " : ""}{c.label}</li>
              ))}
            </ul>
          </div>
          <button className="btn primary" type="submit" disabled={busy}>Save password</button>
        </form>
      </div>
    </div>
  );
}
