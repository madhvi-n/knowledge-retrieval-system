import {
  IconArrowsSort,
  IconCircleCheck,
  IconFile,
  IconFileText,
  IconFileTypeDocx,
  IconFileTypePdf,
  IconFileTypeXls,
  IconPresentation,
  IconRefresh,
  IconReplace,
  IconTrash,
  IconUpload,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../../api/client";
import type { DocRow, JobRow } from "../../api/types";
import { replaceFile, uploadFiles } from "../../api/upload";
import { usePrivacy } from "../../privacy";
import { useAuth } from "../../auth";
import { Dialog } from "../../components/Dialog";
import { formatWhen, STAGE_LABEL, typeLabel } from "../../format";
import { useTitle } from "../../title";
import { track } from "../../analytics";

const ICON = { size: 16, stroke: 1.5 };
const TYPE_ICON: Record<string, typeof IconFile> = {
  PDF: IconFileTypePdf,
  Word: IconFileTypeDocx,
  Excel: IconFileTypeXls,
  PowerPoint: IconPresentation,
  HTML: IconFileText,
  Markdown: IconFileText,
  Text: IconFileText,
};
const STATUS_LABEL = { queued: "Queued", processing: "Processing", ready: "Ready", failed: "Failed" };

type SortKey = "name" | "pages" | "chunks" | "status" | "updated_at";
interface Upload {
  id: number;
  name: string;
  state: "waiting" | "uploading" | "queued" | "skipped" | "rejected";
  progress: number;
  reason?: string;
}
let uploadId = 0;

export function Documents() {
  const { uploads: limits } = usePrivacy();
  const MAX_FILES = limits.max_files || 1; // the server's limits; 1 only until they have loaded
  const MAX_MB = limits.max_mb;
  const SUPPORTED = limits.supported;
  useTitle("Documents");
  const { me } = useAuth();
  const [params, setParams] = useSearchParams();
  const collections = me?.readable_collections ?? [];
  const collectionId = params.get("collection") ?? collections[0]?.id ?? "";
  const canEdit = !!me?.editable_collection_ids.includes(collectionId);

  const [docs, setDocs] = useState<DocRow[] | null>(null);
  const [jobs, setJobs] = useState<Record<string, JobRow>>({});
  const [error, setError] = useState<string | null>(null);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [dragging, setDragging] = useState(false);
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "name", dir: 1 });
  const [statusFilter, setStatusFilter] = useState("all");
  const [typeFilter, setTypeFilter] = useState("all");
  const [removing, setRemoving] = useState<DocRow | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const replacer = useRef<HTMLInputElement>(null);
  const replaceTarget = useRef<DocRow | null>(null);

  const load = useCallback(async () => {
    if (!collectionId) return;
    try {
      const rows = await api<DocRow[]>(`/collections/${collectionId}/documents`);
      setDocs(rows);
      setError(null);
      if (canEdit) {
        const list = await api<JobRow[]>(`/jobs?collection_id=${collectionId}`);
        setJobs(Object.fromEntries(list.map((j) => [j.document_id, j])));
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The documents couldn't be loaded.");
    }
  }, [collectionId, canEdit]);

  useEffect(() => {
    setDocs(null);
    setUploads([]);
    void load();
  }, [load]);

  // Keep progress live while anything is still being processed.
  const busy = docs?.some((d) => d.status === "queued" || d.status === "processing") ?? false;
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(() => void load(), 2000);
    return () => clearInterval(t);
  }, [busy, load]);

  function patchUpload(ids: number[], change: Partial<Upload> | ((u: Upload) => Partial<Upload>)) {
    setUploads((all) => all.map((u) => (ids.includes(u.id) ? { ...u, ...(typeof change === "function" ? change(u) : change) } : u)));
  }

  async function handleFiles(list: FileList | File[]) {
    const files = Array.from(list);
    if (!files.length || !canEdit) return;
    const items: Upload[] = files.map((f) => ({ id: ++uploadId, name: f.name, state: "waiting", progress: 0 }));
    setUploads((u) => [...items, ...u]);
    const sendable: { file: File; item: Upload }[] = [];
    files.forEach((file, i) => {
      if (file.size > MAX_MB * 1024 * 1024) patchUpload([items[i].id], { state: "rejected", reason: `This file is larger than ${MAX_MB} MB.` });
      else sendable.push({ file, item: items[i] });
    });
    for (let i = 0; i < sendable.length; i += MAX_FILES) {
      const batch = sendable.slice(i, i + MAX_FILES);
      const ids = batch.map((b) => b.item.id);
      patchUpload(ids, { state: "uploading", progress: 0 });
      try {
        const results = await uploadFiles(collectionId, batch.map((b) => b.file), (f) => patchUpload(ids, { progress: f }));
        results.forEach((r, k) => patchUpload([ids[k]], { state: r.status, progress: 1, reason: r.reason ?? undefined }));
        track("document_uploaded", { files: results.filter((r) => r.status === "queued").length });
      } catch (e) {
        patchUpload(ids, { state: "rejected", reason: e instanceof Error ? e.message : "The upload failed." });
      }
    }
    void load();
  }

  async function act(path: string, method: string, done: string) {
    setNotice(null);
    setError(null);
    try {
      await api(path, { method });
      setNotice(done);
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That didn't work. Try again.");
    }
  }

  async function onReplace(files: FileList | null) {
    const target = replaceTarget.current;
    if (!files?.[0] || !target) return;
    setError(null);
    try {
      await replaceFile(target.id, files[0]);
      setNotice(`A new version of “${target.name}” is being processed.`);
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The file couldn't be replaced.");
    }
    if (replacer.current) replacer.current.value = "";
  }

  const types = useMemo(() => [...new Set((docs ?? []).map((d) => typeLabel(d.mime_type)))].sort(), [docs]);
  const shown = useMemo(() => {
    const rows = (docs ?? []).filter((d) => (statusFilter === "all" || d.status === statusFilter) && (typeFilter === "all" || typeLabel(d.mime_type) === typeFilter));
    const val = (d: DocRow): string | number => (sort.key === "updated_at" ? new Date(d.updated_at).getTime() : sort.key === "name" ? d.name.toLowerCase() : sort.key === "status" ? d.status : d[sort.key] ?? -1);
    return [...rows].sort((a, b) => (val(a) < val(b) ? -sort.dir : val(a) > val(b) ? sort.dir : 0));
  }, [docs, statusFilter, typeFilter, sort]);

  const th = (key: SortKey, label: string) => (
    <th aria-sort={sort.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
      <button className="thbtn" onClick={() => setSort((s) => ({ key, dir: s.key === key ? (-s.dir as 1 | -1) : 1 }))}>
        {label} <IconArrowsSort size={12} stroke={1.5} aria-hidden="true" />
      </button>
    </th>
  );

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    void handleFiles(e.dataTransfer.files);
  };

  if (collections.length === 0) {
    return (
      <div className="page-pad">
        <h1>Documents</h1>
        <p className="muted">You don't have access to any collections yet. Ask an admin to give you access.</p>
      </div>
    );
  }

  return (
    <div className="page-pad wide">
      <div className="pagehead">
        <h1>Documents</h1>
        <div>
          <label className="sr-only" htmlFor="collection">Collection</label>
          <select id="collection" className="field" value={collectionId} onChange={(e) => setParams({ collection: e.target.value })}>
            {collections.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </div>
      </div>

      {canEdit && (
        <div
          className={`drop${dragging ? " over" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <IconUpload size={22} stroke={1.5} aria-hidden="true" />
          <div>
            <b>Add documents</b>
            <p className="muted">Drag files here, or choose them. {SUPPORTED}. Up to {MAX_MB} MB each, {MAX_FILES} at a time.</p>
          </div>
          <button className="btn" onClick={() => picker.current?.click()}>Choose files</button>
          <input ref={picker} className="sr-only" type="file" multiple aria-label="Choose files to add" tabIndex={-1} onChange={(e) => { void handleFiles(e.target.files ?? []); e.target.value = ""; }} />
        </div>
      )}

      {uploads.length > 0 && (
        <ul className="uploads" aria-label="Uploads">
          {uploads.map((u) => (
            <li key={u.id} className={u.state}>
              <span className="uname">{u.name}</span>
              <span className="ustate">
                {u.state === "waiting" && "Waiting"}
                {u.state === "uploading" && <><progress max={1} value={u.progress} aria-label={`Uploading ${u.name}`} /> {Math.round(u.progress * 100)}%</>}
                {u.state === "queued" && <><IconCircleCheck {...ICON} aria-hidden="true" /> Uploaded; processing next</>}
                {u.state === "skipped" && u.reason}
                {u.state === "rejected" && <span className="err">{u.reason}</span>}
              </span>
              {(u.state === "queued" || u.state === "skipped" || u.state === "rejected") && (
                <button className="btn ghost icon sm" aria-label={`Dismiss ${u.name}`} onClick={() => setUploads((all) => all.filter((x) => x.id !== u.id))}><IconX size={14} stroke={1.5} /></button>
              )}
            </li>
          ))}
        </ul>
      )}

      {error && <p className="alert" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}

      <div className="filters">
        <label>Status <select aria-label="Filter by status" className="field" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
          <option value="all">All</option>
          {Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select></label>
        <label>Type <select aria-label="Filter by type" className="field" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
          <option value="all">All</option>
          {types.map((t) => <option key={t} value={t}>{t}</option>)}
        </select></label>
      </div>

      {docs === null ? (
        <p className="muted" role="status">Loading…</p>
      ) : docs.length === 0 ? (
        <div className="emptybox"><b>No documents yet</b><p className="muted">{canEdit ? "Add the first document above." : "An editor needs to add documents to this collection."}</p></div>
      ) : shown.length === 0 ? (
        <p className="muted">No documents match these filters.</p>
      ) : (
        <div className="tablewrap">
          <table className="table">
            <thead>
              <tr>
                {th("name", "Name")}{th("pages", "Pages")}{th("chunks", "Passages")}{th("status", "Status")}
                <th>Updated by</th>{th("updated_at", "Updated")}
                <th><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((d) => {
                const label = typeLabel(d.mime_type);
                const Icon = TYPE_ICON[label] ?? IconFile;
                const job = jobs[d.id];
                const working = d.status === "queued" || d.status === "processing";
                return (
                  <tr key={d.id}>
                    <td className="namecell"><div className="nameline"><Icon {...ICON} aria-label={label} role="img" /> <Link to={`/documents/${d.id}`}>{d.name}</Link></div></td>
                    <td className="num">{d.pages ?? "–"}</td>
                    <td className="num">{d.chunks ?? "–"}</td>
                    <td className="statuscell">
                      {working ? (
                        <div>
                          <span>{job?.stage && job.state === "processing" ? STAGE_LABEL[job.stage] ?? job.stage : STATUS_LABEL[d.status]}</span>
                          {job && <progress max={100} value={job.progress} aria-label={`Progress for ${d.name}`} />}
                          {job?.error && <p className="muted">{job.error}</p>}
                        </div>
                      ) : d.status === "failed" ? (
                        <div>
                          <span className="tag fail">Failed</span>
                          <p className="reason">{d.error}</p>
                          {canEdit && <button className="btn sm" onClick={() => void act(`/documents/${d.id}/reindex`, "POST", `“${d.name}” is being processed again.`)}>Retry</button>}
                        </div>
                      ) : (
                        <div>
                          <span className="tag ok">Ready</span>
                          {d.error && <p className="muted">{d.error}</p>}
                        </div>
                      )}
                    </td>
                    <td>{d.updated_by ?? "–"}</td>
                    <td>{formatWhen(d.updated_at)}</td>
                    <td className="actions">
                      <Link className="btn ghost sm" to={`/documents/${d.id}`}>Open</Link>
                      {canEdit && (
                        <>
                          <button className="btn ghost icon sm" aria-label={`Replace ${d.name}`} title="Replace with a new version" disabled={working} onClick={() => { replaceTarget.current = d; replacer.current?.click(); }}><IconReplace {...ICON} /></button>
                          <button className="btn ghost icon sm" aria-label={`Re-index ${d.name}`} title="Process again" disabled={working} onClick={() => void act(`/documents/${d.id}/reindex`, "POST", `“${d.name}” is being processed again.`)}><IconRefresh {...ICON} /></button>
                          <button className="btn ghost icon sm" aria-label={`Remove ${d.name}`} title="Remove" onClick={() => setRemoving(d)}><IconTrash {...ICON} /></button>
                        </>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <input ref={replacer} className="sr-only" type="file" aria-label="Choose the replacement file" tabIndex={-1} onChange={(e) => void onReplace(e.target.files)} />

      <details className="explain">
        <summary>How a document becomes searchable</summary>
        <ol>
          <li><b>Reading.</b> The file is opened safely and its text is pulled out. Scanned pages are read with text recognition.</li>
          <li><b>Splitting.</b> The text is cut into passages of a few paragraphs, at headings and sentence ends, with a little overlap so nothing is lost at the edges.</li>
          <li><b>Embedding.</b> Each passage gets a numeric fingerprint of its meaning, so a question can find passages that say the same thing in different words.</li>
          <li><b>Saving.</b> The passages go into the search index. Only then does a new version replace the old one, so answers never go missing while a file is processed.</li>
        </ol>
      </details>

      {removing && (
        <Dialog
          title={`Remove “${removing.name}”?`}
          onClose={() => setRemoving(null)}
          actions={
            <>
              <button className="btn" onClick={() => setRemoving(null)}>Cancel</button>
              <button className="btn primary" onClick={() => { const d = removing; setRemoving(null); void act(`/documents/${d.id}`, "DELETE", `“${d.name}” was removed.`); }}>Remove document</button>
            </>
          }
        >
          <p>It stops appearing in answers straight away. The file is kept for 30 days in case it is needed, then deleted for good.</p>
        </Dialog>
      )}
    </div>
  );
}
