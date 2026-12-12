import { IconDownload } from "@tabler/icons-react";
import { useState } from "react";

import type { Usage as UsageData } from "../../api/types";
import { useTitle } from "../../title";
import { AdminGate, Bars, ErrorBox, fmtUsd, Loading, nf, RangePicker, Stat, TableWrap, useLoad } from "./common";

type Measure = "questions" | "cost";

export function Usage() {
  useTitle("Usage");
  return <AdminGate title="Usage"><UsagePage /></AdminGate>;
}

function UsagePage() {
  const [days, setDays] = useState(30);
  const [measure, setMeasure] = useState<Measure>("questions");
  const { data, error, reload } = useLoad<UsageData>(`/admin/usage?days=${days}`, "Usage figures couldn't be loaded.");

  return (
    <div className="page-pad wide">
      <div className="pagehead">
        <h1>Usage</h1>
        <div className="savebar">
          <RangePicker days={days} onChange={setDays} />
          <a className="btn" href={`/api/admin/usage/export.csv?days=${days}`} download><IconDownload size={16} stroke={1.5} aria-hidden="true" /> Export CSV</a>
        </div>
      </div>
      <p className="muted">How much the assistant has been used, and what it cost. Token counts and prices are estimates, worked out from the size of each question and answer and from published prices. Your provider's bill is the real figure.</p>
      {error && <ErrorBox text={error} onRetry={reload} />}
      {!data ? !error && <Loading /> : (
        <>
          <dl className="stats">
            <Stat label="Questions" value={nf.format(data.totals.questions)} />
            <Stat label="Tokens in (estimated)" value={nf.format(data.totals.input_tokens)} note="Text sent to the model" />
            <Stat label="Tokens out (estimated)" value={nf.format(data.totals.output_tokens)} note="Text the model wrote" />
            <Stat label="Cost (estimated)" value={fmtUsd(data.totals.cost_usd)} />
          </dl>

          <section className="card2" aria-labelledby="u-day">
            <div className="pagehead">
              <h2 id="u-day">Each day</h2>
              <div className="seg" role="group" aria-label="Show by day">
                <button aria-pressed={measure === "questions"} onClick={() => setMeasure("questions")}>Questions</button>
                <button aria-pressed={measure === "cost"} onClick={() => setMeasure("cost")}>Cost</button>
              </div>
            </div>
            {data.totals.questions === 0 ? (
              <div className="emptybox"><b>No questions yet</b><p className="muted">Nobody has asked a question in the last {days} days.</p></div>
            ) : measure === "questions" ? (
              <Bars key="q" rows={data.by_day.map((d) => ({ date: d.date, values: [d.questions] }))} series={[{ label: "Questions", tone: "a" }]}
                caption="Questions each day" summary={`Questions each day over the last ${days} days: ${nf.format(data.totals.questions)} in total.`} />
            ) : (
              <Bars key="c" rows={data.by_day.map((d) => ({ date: d.date, values: [d.cost_usd] }))} series={[{ label: "Cost", tone: "a" }]} format={fmtUsd}
                caption="Estimated cost each day" summary={`Estimated cost each day over the last ${days} days: ${fmtUsd(data.totals.cost_usd)} in total.`} />
            )}
          </section>

          <div className="twocol">
            <section className="card2" aria-labelledby="u-users">
              <h2 id="u-users">Top users by cost</h2>
              {data.top_users.length === 0 ? <p className="muted">No one has asked a question in this period.</p> : (
                <TableWrap label="Top users">
                  <table className="table">
                    <thead><tr><th>Person</th><th className="num">Questions</th><th className="num">Cost</th></tr></thead>
                    <tbody>{data.top_users.map((u) => <tr key={u.user_id}><td><b>{u.name}</b><br /><span className="muted">{u.email}</span></td><td className="num">{nf.format(u.questions)}</td><td className="num">{fmtUsd(u.cost_usd)}</td></tr>)}</tbody>
                  </table>
                </TableWrap>
              )}
            </section>
            <section className="card2" aria-labelledby="u-cols">
              <h2 id="u-cols">Top collections by cost</h2>
              {data.top_collections.length === 0 ? <p className="muted">No collection has been searched in this period.</p> : (
                <TableWrap label="Top collections">
                  <table className="table">
                    <thead><tr><th>Collection</th><th className="num">Questions</th><th className="num">Cost</th></tr></thead>
                    <tbody>{data.top_collections.map((c) => <tr key={c.collection_id}><td>{c.name}</td><td className="num">{nf.format(c.questions)}</td><td className="num">{fmtUsd(c.cost_usd)}</td></tr>)}</tbody>
                  </table>
                </TableWrap>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
