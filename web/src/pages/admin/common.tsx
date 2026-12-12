import { IconCheck, IconCopy } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { api, ApiError } from "../../api/client";
import { useAuth } from "../../auth";
import { Dialog } from "../../components/Dialog";

export const nf = new Intl.NumberFormat();

export function message(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

/** "2026-12-01" as "1 Dec", read as a calendar day so the time zone can't shift it. */
export function fmtDay(date: string): string {
  const [y, m, d] = date.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString([], { day: "numeric", month: "short" });
}

export function fmtUsd(n: number): string {
  if (n === 0) return "$0.00";
  if (n < 0.01) return "under $0.01";
  return `$${n.toFixed(2)}`;
}

/** "user_invited" as "User invited". */
export function humanize(s: string): string {
  const t = s.replace(/[_-]+/g, " ").trim();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/** Only admins reach these pages; everyone else is told so instead of seeing errors. */
export function AdminGate({ title, children }: { title: string; children: ReactNode }) {
  const { me } = useAuth();
  if (me?.user.role !== "admin") {
    return (
      <div className="page-pad">
        <h1>{title}</h1>
        <p className="muted">Only admins can use this page.</p>
      </div>
    );
  }
  return <>{children}</>;
}

export function Loading({ what = "Loading…" }: { what?: string }) {
  return <p className="muted" role="status">{what}</p>;
}

export function ErrorBox({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <div className="alert errbox" role="alert">
      <span>{text}</span>
      {onRetry && <button className="btn sm" onClick={onRetry}>Try again</button>}
    </div>
  );
}

/** Fetch one URL; blanks while a new one loads; `reload` fetches it again. */
export function useLoad<T>(path: string | null, failure: string) {
  const [state, setState] = useState<{ data: T | null; error: string | null }>({ data: null, error: null });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (path === null) return;
    const ctl = new AbortController();
    setState({ data: null, error: null });
    api<T>(path, { signal: ctl.signal })
      .then((data) => setState({ data, error: null }))
      .catch((e) => {
        if (!ctl.signal.aborted) setState({ data: null, error: message(e, failure) });
      });
    return () => ctl.abort();
  }, [path, tick, failure]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, reload };
}

/** 7 / 30 / 90 days. */
export const RANGES = [7, 30, 90] as const;

export function RangePicker({ days, onChange }: { days: number; onChange: (d: number) => void }) {
  return (
    <div className="seg" role="group" aria-label="Time range">
      {RANGES.map((d) => (
        <button key={d} aria-pressed={days === d} onClick={() => onChange(d)}>Last {d} days</button>
      ))}
    </div>
  );
}

/** A table that scrolls sideways inside its box; focusable so a keyboard can scroll it. */
export function TableWrap({ label, children }: { label: string; children: ReactNode }) {
  return <div className="tablewrap" role="region" aria-label={label} tabIndex={0}>{children}</div>;
}

export function Stat({ label, value, note }: { label: string; value: ReactNode; note?: string }) {
  return (
    <div className="stat">
      <dt>{label}</dt>
      <dd>{value}{note && <span className="muted note">{note}</span>}</dd>
    </div>
  );
}

// ------------------------------------------------------------------ chart

export interface BarSeries {
  label: string;
  tone: "a" | "b";
}
export interface BarRow {
  date: string;
  values: number[];
}

/**
 * Bars by day, drawn as plain SVG. The picture has a text summary, and a hidden table
 * holds every number, so nothing depends on seeing colour.
 */
export function Bars({ rows, series, caption, summary, format = (n) => nf.format(n) }: {
  rows: BarRow[];
  series: BarSeries[];
  caption: string;
  summary: string;
  format?: (n: number) => string;
}) {
  const totals = rows.map((r) => r.values.reduce((a, b) => a + b, 0));
  const max = Math.max(...totals, 0);
  const sums = series.map((_, i) => rows.reduce((a, r) => a + r.values[i], 0));
  const width = Math.max(rows.length, 1) * 10;
  return (
    <figure className="chart">
      <figcaption className="muted">{caption}</figcaption>
      <svg viewBox={`0 0 ${width} 100`} preserveAspectRatio="none" role="img" aria-label={summary}>
        <line className="axis" x1="0" x2={width} y1="99.5" y2="99.5" />
        {rows.map((r, i) => {
          let y = 100;
          return (
            <g key={r.date}>
              <title>{`${fmtDay(r.date)}: ${series.map((s, k) => `${format(r.values[k])} ${s.label.toLowerCase()}`).join(", ")}`}</title>
              {r.values.map((v, k) => {
                const h = max ? (v / max) * 94 : 0;
                y -= h;
                return h > 0 ? <rect key={k} className={`bar-${series[k].tone}`} x={i * 10 + 1} width="8" y={y} height={h} /> : null;
              })}
            </g>
          );
        })}
      </svg>
      <div className="chartaxis" aria-hidden="true">
        <span>{rows.length ? fmtDay(rows[0].date) : ""}</span>
        <span>{max ? `Most in a day: ${format(max)}` : ""}</span>
        <span>{rows.length ? fmtDay(rows[rows.length - 1].date) : ""}</span>
      </div>
      <ul className="chartlegend">
        {series.map((s, i) => (
          <li key={s.label}><span className={`swatch bar-${s.tone}`} aria-hidden="true" />{s.label}: <b>{format(sums[i])}</b></li>
        ))}
      </ul>
      <table className="sr-only">
        <caption>{caption}</caption>
        <thead><tr><th scope="col">Day</th>{series.map((s) => <th key={s.label} scope="col">{s.label}</th>)}</tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.date}><th scope="row">{fmtDay(r.date)}</th>{r.values.map((v, k) => <td key={k}>{format(v)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

// ------------------------------------------------------------------ one-time link

/** Shows a one-time setup link with a copy button. The server does not keep it. */
export function LinkDialog({ title, who, path, onClose }: { title: string; who: string; path: string; onClose: () => void }) {
  const link = new URL(path, window.location.origin).toString();
  const [copied, setCopied] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      input.current?.select(); // no clipboard access: leave the link selected so it can be copied by hand
      setCopied(false);
    }
  }
  return (
    <Dialog title={title} onClose={onClose} actions={<button className="btn primary" onClick={onClose}>Done</button>}>
      <p>Give this link to {who}. They use it to choose a password. It works once, and it is not saved anywhere, so copy it now. Once you close this window you can't see it again.</p>
      <label className="lbl" htmlFor="setup-link">One-time link</label>
      <div className="copyrow">
        <input id="setup-link" ref={input} className="field mono" readOnly value={link} onFocus={(e) => e.currentTarget.select()} />
        <button className="btn" onClick={() => void copy()}>{copied ? <IconCheck size={16} stroke={1.5} aria-hidden="true" /> : <IconCopy size={16} stroke={1.5} aria-hidden="true" />} {copied ? "Copied" : "Copy link"}</button>
      </div>
      <p className="muted" role="status">{copied ? "Link copied." : ""}</p>
    </Dialog>
  );
}
