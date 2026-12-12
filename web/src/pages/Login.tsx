import { useState, type FormEvent } from "react";
import { Link, Navigate } from "react-router-dom";

import { api, ApiError } from "../api/client";
import { useAuth } from "../auth";
import { useTitle } from "../title";

export function Login() {
  useTitle("Sign in");
  const { me, notice, signedIn } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [needsCode, setNeedsCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (me) return <Navigate to={me.user.must_change_password ? "/set-password" : "/ask"} replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ needs_code?: boolean; csrf_token?: string }>("/auth/login", {
        method: "POST",
        body: { email, password, code: needsCode ? code.trim() : undefined },
      });
      if (r.needs_code) setNeedsCode(true);
      else if (r.csrf_token) await signedIn(r.csrf_token);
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
          <div className="brand-name">Retriv</div>
          <p className="muted">Intelligent Knowledge Retrieval Powered by Hybrid RAG.</p>
        </div>
        {notice && !error && <p className="notice" role="status">{notice}</p>}
        <form onSubmit={submit}>
          {error && <p className="alert" role="alert">{error}</p>}
          {!needsCode ? (
            <>
              <div>
                <label className="lbl" htmlFor="email">Email</label>
                <input id="email" className="field" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <div>
                <label className="lbl" htmlFor="password">Password</label>
                <input id="password" className="field" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
              </div>
            </>
          ) : (
            <div>
              <label className="lbl" htmlFor="code">6-digit code from your authenticator app</label>
              <input id="code" className="field mono" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required autoFocus value={code} onChange={(e) => setCode(e.target.value)} />
            </div>
          )}
          <button className="btn primary" type="submit" disabled={busy}>{needsCode ? "Confirm" : "Sign in"}</button>
        </form>
        <p className="muted small"><Link to="/cookies">Cookie policy</Link></p>
      </div>
    </div>
  );
}
