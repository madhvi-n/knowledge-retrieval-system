import { IconArrowLeft, IconRestore, IconX } from "@tabler/icons-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../../api/client";
import type { DocDetail, Passage } from "../../api/types";
import { Dialog } from "../../components/Dialog";
import { formatSize, formatWhen, typeLabel } from "../../format";
import { useTitle } from "../../title";

/** The passage text split around the parts that repeat earlier text, which are shown muted. */
export function mutedParts(text: string, muted: [number, number][]): { text: string; muted: boolean }[] {
  const out: { text: string; muted: boolean }[] = [];
  let at = 0;
  for (const [start, end] of [...muted].sort((a, b) => a[0] - b[0])) {
    if (start > at) out.push({ text: text.slice(at, start), muted: false });
    out.push({ text: text.slice(start, end), muted: true });
    at = end;
  }
  if (at < text.length) out.push({ text: text.slice(at), muted: false });
  return out;
}

export function PassageText({ p }: { p: Passage }) {
  if (p.text === null) return <span className="muted">This passage isn't available.</span>;
  return (
    <>
      {mutedParts(p.text, p.muted).map((s, i) => (s.muted ? <span key={i} className="mutedtext" title="Repeated from the previous passage">{s.text}</span> : <Fragment key={i}>{s.text}</Fragment>))}
    </>
  );
}

export function DocumentDetail() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"passages" | "versions">("passages");
  const [selected, setSelected] = useState<string | null>(null);
  const [restoring, setRestoring] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const scrolled = useRef(false);
  useTitle(doc?.name ?? "Document");

  const load = useCallback(async () => {
    try {
      setDoc(await api<DocDetail>(`/documents/${id}`));
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "This document couldn't be opened.");
    }
  }, [id]);
  useEffect(() => void load(), [load]);

  // A link from a citation (?page=4&passage=<id>) scrolls to that passage and marks it.
  const wanted = params.get("passage");
  useEffect(() => {
    if (!doc || scrolled.current) return;
    const target = wanted && doc.passages.find((p) => p.id === wanted);
    const page = Number(params.get("page"));
    const el = target ? document.getElementById(`p-${target.id}`) : page ? document.getElementById(`page-${page}`) : null;
    if (el) {
      scrolled.current = true;
      el.scrollIntoView({ block: "center" });
      if (target) {
        setSelected(target.id);
        setInspectorOpen(true);
      }
    }
  }, [doc, wanted, params]);

  const byPage = useMemo(() => {
    const map = new Map<number | null, Passage[]>();
    for (const p of doc?.passages ?? []) map.set(p.page, [...(map.get(p.page) ?? []), p]);
    return [...map.entries()];
  }, [doc]);
  const current = doc?.passages.find((p) => p.id === selected) ?? null;

  async function restore(versionId: string) {
    setRestoring(null);
    try {
      await api(`/documents/${id}/versions/${versionId}/restore`, { method: "POST" });
      setNotice("The earlier version is being processed and will replace the current one when it is ready.");
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That version couldn't be restored.");
    }
  }

  if (error && !doc) return <div className="page-pad"><p className="alert" role="alert">{error}</p><Link to="/documents">Back to documents</Link></div>;
  if (!doc) return <div className="page-pad muted" role="status">Loading…</div>;

  return (
    <div className="docpage">
      <div className="dochead">
        <Link className="btn ghost icon" to={`/documents?collection=${doc.collection_id}`} aria-label="Back to documents"><IconArrowLeft size={18} stroke={1.5} /></Link>
        <h1>{doc.name}</h1>
        <div className="tabs" role="tablist" aria-label="Document views">
          <button role="tab" aria-selected={tab === "passages"} onClick={() => setTab("passages")}>Passages</button>
          <button role="tab" aria-selected={tab === "versions"} onClick={() => setTab("versions")}>Versions</button>
        </div>
      </div>
      {error && <p className="alert" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}
      {doc.error && doc.status !== "failed" && <p className="notice">{doc.error}</p>}
      {doc.status === "failed" && <p className="alert" role="alert">{doc.error}</p>}

      {tab === "passages" ? (
        doc.passages.length === 0 ? (
          <p className="page-pad muted">{doc.status === "ready" ? "This document has no passages." : "Passages appear here once the document has been processed."}</p>
        ) : (
          <div className="docbody">
            <nav className="rail" aria-label="Pages">
              {byPage.map(([page, list]) => (
                <a key={String(page)} href={`#page-${page ?? "all"}`} onClick={(e) => { e.preventDefault(); document.getElementById(`page-${page ?? "all"}`)?.scrollIntoView(); }}>
                  {page === null ? "Whole document" : `Page ${page}`} <span className="muted">{list.length}</span>
                </a>
              ))}
            </nav>
            <div className="passages">
              {byPage.map(([page, list]) => (
                <section key={String(page)} id={`page-${page ?? "all"}`} aria-label={page === null ? "Whole document" : `Page ${page}`}>
                  <h2>{page === null ? "Whole document" : `Page ${page}`}{doc.pages ? <span className="muted"> of {doc.pages}</span> : null}</h2>
                  {list.map((p) => (
                    <button key={p.id} id={`p-${p.id}`} className={`passage${selected === p.id ? " selected" : ""}`} aria-pressed={selected === p.id} onClick={() => { setSelected(p.id); setInspectorOpen(true); }}>
                      {p.heading_path && <span className="crumb">{p.heading_path}</span>}
                      <span className="ptext"><PassageText p={p} /></span>
                    </button>
                  ))}
                </section>
              ))}
            </div>
            <aside className={`inspector${inspectorOpen ? " open" : ""}`} aria-label="Passage details">
              <div style={{ display: "flex", alignItems: "center" }}>
                <h2 style={{ flex: 1 }}>Passage</h2>
                <button className="btn ghost icon sm only-small" aria-label="Close details" onClick={() => setInspectorOpen(false)}><IconX size={16} stroke={1.5} /></button>
              </div>
              {!current ? <p className="muted">Choose a passage to see its details.</p> : (
                <>
                  <dl className="facts">
                    <div><dt>Page</dt><dd>{current.page ?? "–"}</dd></div>
                    <div><dt>Number in document</dt><dd>{current.ordinal + 1}</dd></div>
                    <div><dt>Size</dt><dd>{current.token_count} tokens</dd></div>
                    {current.heading_path && <div><dt>Section</dt><dd>{current.heading_path}</dd></div>}
                    <div><dt>Id</dt><dd className="mono">{current.id}</dd></div>
                  </dl>
                  <blockquote><PassageText p={current} /></blockquote>
                  {current.muted.length > 0 && <p className="muted">The grey text repeats the end of the previous passage.</p>}
                </>
              )}
            </aside>
          </div>
        )
      ) : (
        <div className="page-pad wide">
          <div className="tablewrap">
            <table className="table">
              <thead><tr><th>Uploaded by</th><th>When</th><th>Type</th><th>Size</th><th>Pages</th><th>Passages</th><th>State</th>{doc.can_edit && <th><span className="sr-only">Actions</span></th>}</tr></thead>
              <tbody>
                {doc.versions.map((v) => {
                  const live = v.id === doc.current_version_id;
                  return (
                    <tr key={v.id}>
                      <td>{v.uploaded_by_name ?? "–"}</td>
                      <td>{formatWhen(v.uploaded_at)}</td>
                      <td>{typeLabel(v.mime_type)}</td>
                      <td className="num">{formatSize(v.size_bytes)}</td>
                      <td className="num">{v.pages ?? "–"}</td>
                      <td className="num">{v.chunks ?? "–"}</td>
                      <td>{live ? <span className="tag ok">In use</span> : v.replaced_at ? <span className="tag">Replaced</span> : <span className="tag">Not used</span>}</td>
                      {doc.can_edit && (
                        <td className="actions">
                          {!live && <button className="btn sm" onClick={() => setRestoring(v.id)}><IconRestore size={14} stroke={1.5} /> Restore</button>}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {restoring && (
        <Dialog
          title="Restore this version?"
          onClose={() => setRestoring(null)}
          actions={<><button className="btn" onClick={() => setRestoring(null)}>Cancel</button><button className="btn primary" onClick={() => void restore(restoring)}>Restore version</button></>}
        >
          <p>The file from this version is processed again as a new version. The current version keeps answering questions until the restored one is ready.</p>
        </Dialog>
      )}
    </div>
  );
}
