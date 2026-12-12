import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import { useTitle } from "../title";
import { passwordChecks } from "./SetPassword";

/** Reached from the one-time link an admin sends: choose a password, then sign in. */
export function SetupLink() {
  useTitle("Choose your password");
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api("/auth/set-password", { method: "POST", body: { token, new_password: password } });
      setDone(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
    }
  }

  return (
    <div className="centered">
      <div className="card">
        <div><div className="brand-name">Retriv</div><p className="muted">Intelligent Knowledge Retrieval Powered by Hybrid RAG.</p></div>
        {done ? (
          <>
            <p role="status">Your password is set.</p>
            <Link className="btn primary" to="/login">Sign in</Link>
          </>
        ) : !token ? (
          <p className="alert" role="alert">This link is missing its code. Ask an admin for a new one.</p>
        ) : (
          <form onSubmit={submit}>
            <h1>Choose your password</h1>
            {error && <p className="alert" role="alert">{error}</p>}
            <div>
              <label className="lbl" htmlFor="pw">New password</label>
              <input id="pw" className="field" type="password" autoComplete="new-password" required value={password} onChange={(e) => setPassword(e.target.value)} aria-describedby="pw-rules" />
              <ul className="rules" id="pw-rules">{passwordChecks(password).map((c) => <li key={c.label} className={c.ok ? "ok" : ""}>{c.ok ? "✓ " : ""}{c.label}</li>)}</ul>
            </div>
            <button className="btn primary" type="submit">Set password</button>
          </form>
        )}
      </div>
    </div>
  );
}
