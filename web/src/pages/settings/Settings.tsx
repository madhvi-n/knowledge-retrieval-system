import { useCallback, useEffect, useMemo, useState } from "react";

import { api, ApiError } from "../../api/client";
import type { Estimate, FieldInfo, HistoryRow, SettingsData, SettingValue } from "../../api/types";
import { useAuth } from "../../auth";
import { Dialog } from "../../components/Dialog";
import { formatWhen } from "../../format";
import { useTitle } from "../../title";

const SECTIONS: { title: string; help: string; fields: string[] }[] = [
  { title: "Answer model", help: "The model that writes answers from the passages it is given.", fields: ["answer_model", "max_answer_tokens"] },
  { title: "Embedding model", help: "Turns text into the numbers used to find passages by meaning. Changing it means every document is processed again.", fields: ["embedding_model", "embedding_dim"] },
  { title: "Passages", help: "How documents are cut up, and how many passages go to the model.", fields: ["chunk_size", "chunk_overlap", "top_k_final"] },
  { title: "Retrieval", help: "How many candidates each search step finds, and how they are merged and filtered.", fields: ["top_k_dense", "top_k_sparse", "top_k_fused", "rrf_k", "rerank", "relevance_threshold"] },
  { title: "Memory and cache", help: "How much of a conversation the model remembers, and how long identical questions reuse an answer.", fields: ["memory_window", "answer_cache_seconds"] },
];

const LABEL: Record<string, string> = {
  answer_model: "Answer model",
  max_answer_tokens: "Longest answer (tokens)",
  embedding_model: "Embedding model",
  embedding_dim: "Embedding size",
  chunk_size: "Passage size (tokens)",
  chunk_overlap: "Overlap between passages (tokens)",
  top_k_final: "Passages sent to the model",
  top_k_dense: "Candidates by meaning",
  top_k_sparse: "Candidates by keywords",
  top_k_fused: "Kept after merging",
  rrf_k: "Merge constant",
  rerank: "Reorder passages by relevance",
  relevance_threshold: "Relevance threshold",
  memory_window: "Turns remembered",
  answer_cache_seconds: "Reuse identical answers for",
};
const CACHE_LABEL: Record<string, string> = { "0": "Don't reuse", "900": "15 minutes", "3600": "1 hour", "86400": "1 day" };
const nf = new Intl.NumberFormat();

export function hint(f: FieldInfo): string {
  const def = f.name === "answer_cache_seconds" ? CACHE_LABEL[String(f.default)] : typeof f.default === "boolean" ? (f.default ? "on" : "off") : String(f.default);
  if (f.choices) return `Default ${def}`;
  if (f.min !== undefined && f.max !== undefined) return `Default ${def} · allowed ${nf.format(f.min)} to ${nf.format(f.max)}`;
  return `Default ${def}`;
}

function show(v: SettingValue | null, field: string): string {
  if (v === null) return "–";
  if (field === "answer_cache_seconds") return CACHE_LABEL[String(v)] ?? String(v);
  if (typeof v === "boolean") return v ? "on" : "off";
  return String(v);
}

function EstimateView({ e }: { e: Estimate }) {
  return (
    <>
      <p>Every document is processed again, so the stored passages match the new settings. Questions still work meanwhile{e.changed.some((c) => c === "embedding_model" || c === "embedding_dim") ? ", except that a new embedding size starts an empty search index that fills up as documents finish" : ""}.</p>
      <dl className="facts">
        <div><dt>Documents</dt><dd>{nf.format(e.documents)}</dd></div>
        <div><dt>Passages</dt><dd>{nf.format(e.passages_now)} now, about {nf.format(e.passages_after)} after</dd></div>
        <div><dt>Estimated cost</dt><dd>{e.cost_usd < 0.01 ? "under $0.01" : `about $${e.cost_usd.toFixed(2)}`}</dd></div>
        <div><dt>Estimated time</dt><dd>{e.minutes <= 1 ? "about a minute" : `about ${nf.format(e.minutes)} minutes`}</dd></div>
      </dl>
      <p className="muted">Based on ${e.assumptions.usd_per_million_tokens} per million tokens and {nf.format(e.assumptions.tokens_per_minute)} tokens a minute. Real figures depend on your provider.</p>
    </>
  );
}

export function Settings() {
  useTitle("Settings");
  const { me } = useAuth();
  const [data, setData] = useState<SettingsData | null>(null);
  const [values, setValues] = useState<Record<string, SettingValue>>({});
  const [prompt, setPrompt] = useState("");
  const [history, setHistory] = useState<HistoryRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ estimate: Estimate; run: () => Promise<void>; title: string } | null>(null);
  const admin = me?.user.role === "admin";

  const load = useCallback(async () => {
    try {
      const [s, h] = await Promise.all([api<SettingsData>("/settings"), api<HistoryRow[]>("/settings/history")]);
      setData(s);
      setValues(s.settings);
      setPrompt(s.system_prompt);
      setHistory(h);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Settings couldn't be loaded.");
    }
  }, []);
  useEffect(() => {
    if (admin) void load();
  }, [admin, load]);

  const fields = useMemo(() => Object.fromEntries((data?.fields ?? []).map((f) => [f.name, f])), [data]);
  const changes = useMemo(() => Object.keys(values).filter((k) => data && values[k] !== data.settings[k]), [values, data]);
  const dirty = changes.length > 0 || (data !== null && prompt !== data.system_prompt);

  if (!admin) {
    return (
      <div className="page-pad">
        <h1>Settings</h1>
        <p className="muted">Only admins can change settings.</p>
      </div>
    );
  }

  function patch(): { settings: Record<string, SettingValue>; system_prompt?: string } {
    return { settings: Object.fromEntries(changes.map((k) => [k, values[k]])), system_prompt: data && prompt !== data.system_prompt ? prompt : undefined };
  }

  async function finish(message: string, reindexed: number) {
    setNotice(reindexed ? `${message} ${reindexed} ${reindexed === 1 ? "document is" : "documents are"} being processed again.` : message);
    await load();
  }

  async function save() {
    setError(null);
    setNotice(null);
    try {
      const est = await api<Estimate>("/settings/estimate", { method: "POST", body: patch() });
      const run = async () => {
        setConfirm(null);
        try {
          const r = await api<{ reindexed: number }>("/settings", { method: "PUT", body: { ...patch(), confirm_reindex: true } });
          await finish("Settings saved.", r.reindexed);
        } catch (e) {
          setError(e instanceof ApiError ? e.message : "The settings weren't saved.");
        }
      };
      if (est.needs_reindex) setConfirm({ estimate: est, run, title: "Process every document again?" });
      else {
        await api("/settings", { method: "PUT", body: patch() });
        await finish("Settings saved.", 0);
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The settings weren't saved.");
    }
  }

  async function revert(row: HistoryRow) {
    setError(null);
    setNotice(null);
    const call = (confirmed: boolean) => api<{ saved: boolean; reindexed: number }>(`/settings/history/${row.id}/revert`, { method: "POST", body: { confirm_reindex: confirmed } });
    try {
      const r = await call(false);
      await finish(r.saved ? "Settings put back." : "Those settings are already in use.", r.reindexed);
    } catch (e) {
      const estimate = e instanceof ApiError && e.code === "reindex_required" ? (e.detail?.estimate as Estimate) : null;
      if (estimate) {
        setConfirm({
          estimate,
          title: "Put these settings back?",
          run: async () => {
            setConfirm(null);
            try {
              const r = await call(true);
              await finish("Settings put back.", r.reindexed);
            } catch (err) {
              setError(err instanceof ApiError ? err.message : "The settings weren't put back.");
            }
          },
        });
      } else setError(e instanceof ApiError ? e.message : "The settings weren't put back.");
    }
  }

  function control(name: string) {
    const f = fields[name];
    if (!f || !data) return null;
    const v = values[name];
    const set = (x: SettingValue) => setValues((all) => ({ ...all, [name]: x }));
    const models = name === "answer_model" ? data.answer_models : name === "embedding_model" ? data.embedding_models : null;
    let input;
    if (typeof f.default === "boolean") {
      input = <input id={name} type="checkbox" checked={v === true} onChange={(e) => set(e.target.checked)} />;
    } else if (f.choices || models) {
      const options = (models ?? f.choices!).map(String);
      input = (
        <select id={name} className="field" value={String(v)} onChange={(e) => set(f.choices && typeof f.choices[0] === "number" ? Number(e.target.value) : e.target.value)}>
          {options.map((o) => <option key={o} value={o}>{name === "answer_cache_seconds" ? CACHE_LABEL[o] : o}</option>)}
        </select>
      );
    } else if (typeof f.default === "number") {
      input = <input id={name} className="field" type="number" min={f.min} max={f.max} step={name === "relevance_threshold" ? 0.05 : 1} value={String(v)} onChange={(e) => set(e.target.value === "" ? "" : Number(e.target.value))} />;
    } else {
      input = <input id={name} className="field" value={String(v)} onChange={(e) => set(e.target.value)} />;
    }
    return (
      <div key={name} className="setting">
        <label className="lbl" htmlFor={name}>{LABEL[name] ?? name}{f.needs_reindex && <span className="tag" title="Changing this processes every document again"> Re-indexes</span>}</label>
        {input}
        <p className="muted hint">{hint(f)}</p>
      </div>
    );
  }

  return (
    <div className="page-pad wide settings">
      <div className="pagehead">
        <h1>Settings</h1>
        <div className="savebar">
          <button className="btn" disabled={!dirty} onClick={() => { setValues(data!.settings); setPrompt(data!.system_prompt); }}>Discard changes</button>
          <button className="btn primary" disabled={!dirty} onClick={() => void save()}>Save changes</button>
        </div>
      </div>
      {error && <p className="alert" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}
      {!data ? <p className="muted" role="status">Loading…</p> : (
        <>
          {SECTIONS.map((s) => (
            <section key={s.title} className="card2" aria-labelledby={`s-${s.title}`}>
              <h2 id={`s-${s.title}`}>{s.title}</h2>
              <p className="muted">{s.help}</p>
              <div className="settinggrid">{s.fields.map(control)}</div>
            </section>
          ))}
          <section className="card2" aria-labelledby="s-prompt">
            <h2 id="s-prompt">Answer instructions</h2>
            <p className="muted">Tells the model how to answer. The rules about citing passages and treating documents as data are always added after these and can't be removed.</p>
            <label className="lbl" htmlFor="prompt">Instructions</label>
            <textarea id="prompt" className="field" rows={5} maxLength={4000} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
            <div className="promptbar">
              <span className="muted">{prompt.length.toLocaleString()} of 4,000 characters</span>
              <button className="btn sm" disabled={prompt === data.default_system_prompt} onClick={() => setPrompt(data.default_system_prompt)}>Reset to default</button>
            </div>
          </section>

          <section className="card2" aria-labelledby="s-history">
            <h2 id="s-history">Change history</h2>
            {history.length === 0 ? <p className="muted">Nothing has been changed yet.</p> : (
              <ul className="history">
                {history.map((h, i) => (
                  <li key={h.id}>
                    <div>
                      <b>{h.changed_by ?? "Someone"}</b> <span className="muted">· {formatWhen(h.changed_at)}</span>
                      <ul>
                        {h.changes.map((c) => (
                          <li key={c.field}>{LABEL[c.field] ?? (c.field === "system_prompt" ? "Answer instructions" : c.field)}: <span className="muted">{show(c.from, c.field)}</span> → {show(c.to, c.field)}</li>
                        ))}
                      </ul>
                    </div>
                    {i > 0 && <button className="btn sm" onClick={() => void revert(h)} aria-label={`Put back the settings from ${formatWhen(h.changed_at)}`}>Revert to this</button>}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}

      {confirm && (
        <Dialog
          title={confirm.title}
          onClose={() => setConfirm(null)}
          actions={<><button className="btn" onClick={() => setConfirm(null)}>Cancel</button><button className="btn primary" onClick={() => void confirm.run()}>Process every document again</button></>}
        >
          <EstimateView e={confirm.estimate} />
        </Dialog>
      )}
    </div>
  );
}
