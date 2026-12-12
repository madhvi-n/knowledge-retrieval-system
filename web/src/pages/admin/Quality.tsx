import { useState } from "react";

import type { Quality as QualityData, ThresholdRow } from "../../api/types";
import { formatWhen } from "../../format";
import { useTitle } from "../../title";
import { AdminGate, Bars, ErrorBox, humanize, Loading, nf, RangePicker, Stat, TableWrap, useLoad } from "./common";

const REASON: Record<string, string> = { wrong: "Wrong", incomplete: "Incomplete", wrong_source: "Wrong source", outdated: "Outdated", other: "Other" };
const STATUS = { pass: "Pass", fail: "Fail", "not measured": "Not measured" } as const;
const FAILURE = "Quality figures couldn't be loaded.";

export function Quality() {
  useTitle("Quality");
  return <AdminGate title="Quality"><QualityPage /></AdminGate>;
}

const num = (n: number) => String(Number(n.toFixed(3)));
export function limitText(l: ThresholdRow["limit"]): string {
  return "min" in l ? `at least ${num(l.min)}` : `at most ${num(l.max)}`;
}

function QualityPage() {
  const [days, setDays] = useState(30);
  const { data, error, reload } = useLoad<QualityData>(`/admin/quality?days=${days}`, FAILURE);

  return (
    <div className="page-pad wide">
      <div className="pagehead">
        <h1>Quality</h1>
        <RangePicker days={days} onChange={setDays} />
      </div>
      <p className="muted">How well answers are working: what people thought of them, what the documents couldn't answer, and how the latest evaluation went.</p>
      {error && <ErrorBox text={error} onRetry={reload} />}
      {!data ? !error && <Loading /> : <Body data={data} days={days} />}
    </div>
  );
}

export function Body({ data, days }: { data: QualityData; days: number }) {
  const { feedback: f, thumbs_down: down, abstained, eval: ev } = data;
  const rated = f.up + f.down;
  return (
    <>
      <section className="card2" aria-labelledby="q-fb">
        <h2 id="q-fb">Were answers helpful?</h2>
        {rated === 0 ? (
          <div className="emptybox"><b>No ratings yet</b><p className="muted">Nobody has rated an answer in the last {days} days.</p></div>
        ) : (
          <>
            <dl className="stats">
              <Stat label="Thumbs up" value={f.up_share === null ? "–" : `${Math.round(f.up_share * 100)}%`} note={`${nf.format(f.up)} of ${nf.format(rated)} rated ${rated === 1 ? "answer" : "answers"}`} />
            </dl>
            <Bars
              rows={f.by_day.map((d) => ({ date: d.date, values: [d.up, d.down] }))}
              series={[{ label: "Thumbs up", tone: "a" }, { label: "Thumbs down", tone: "b" }]}
              caption="Ratings each day"
              summary={`Ratings each day over the last ${days} days: ${f.up} thumbs up and ${f.down} thumbs down.`}
            />
          </>
        )}
      </section>

      <section className="card2" aria-labelledby="q-down">
        <h2 id="q-down">Latest answers marked not helpful</h2>
        {down.length === 0 ? (
          <p className="muted">No answers were marked not helpful in the last {days} days.</p>
        ) : (
          <ul className="downlist">
            {down.map((d) => (
              <li key={d.message_id}>
                <h3>{d.question}</h3>
                <p className="muted">{d.user} · {formatWhen(d.when)}{d.reason ? <> · Reason: <b>{REASON[d.reason] ?? humanize(d.reason)}</b></> : null}</p>
                {d.comment && <p className="comment">“{d.comment}”</p>}
                <details>
                  <summary>Show the answer and its sources</summary>
                  <p className="answertext">{d.answer}</p>
                  {d.sources.length === 0 ? <p className="muted">No sources were used.</p> : (
                    <ul className="srclist" aria-label="Sources">
                      {d.sources.map((s) => (
                        <li key={s.n}>[{s.n}] {s.document}{s.page !== null ? `, page ${s.page}` : ""} <span className={s.cited ? "tag cited" : "tag"}>{s.cited ? "Cited" : "Not cited"}</span></li>
                      ))}
                    </ul>
                  )}
                </details>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="card2" aria-labelledby="q-abs">
        <h2 id="q-abs">Questions the documents couldn't answer</h2>
        {abstained.length === 0 ? (
          <p className="muted">Every question in the last {days} days found something to answer from.</p>
        ) : (
          <TableWrap label="Questions the documents couldn't answer">
            <table className="table">
              <thead><tr><th>Question</th><th className="num">Times asked</th><th>Last asked</th></tr></thead>
              <tbody>{abstained.map((a) => <tr key={a.question}><td>{a.question}</td><td className="num">{nf.format(a.count)}</td><td>{formatWhen(a.last_asked)}</td></tr>)}</tbody>
            </table>
          </TableWrap>
        )}
      </section>

      <section className="card2" aria-labelledby="q-eval">
        <h2 id="q-eval">Latest evaluation</h2>
        {!ev ? (
          <div className="emptybox"><b>No evaluation has been run yet.</b><p className="muted">An evaluation asks a fixed set of questions and scores the answers, so you can see whether changes helped or hurt.</p></div>
        ) : (
          <>
            <p>
              <b>{ev.name}</b> <span className="muted">· {formatWhen(ev.created_at)}</span>{" "}
              <span className={ev.passed === true ? "tag ok" : ev.passed === false ? "tag fail" : "tag"}>{ev.passed === true ? "Passed" : ev.passed === false ? "Failed" : "Not measured"}</span>
            </p>
            <TableWrap label="Evaluation results">
              <table className="table">
                <thead><tr><th>Measure</th><th className="num">Result</th><th>Needs to be</th><th>Outcome</th></tr></thead>
                <tbody>
                  {ev.thresholds.map((t) => (
                    <tr key={t.metric}>
                      <td>{humanize(t.metric)}</td>
                      <td className="num">{t.value === null ? "–" : num(t.value)}</td>
                      <td>{limitText(t.limit)}</td>
                      <td><span className={t.status === "pass" ? "tag ok" : t.status === "fail" ? "tag fail" : "tag"}>{STATUS[t.status]}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableWrap>
          </>
        )}
      </section>
    </>
  );
}
