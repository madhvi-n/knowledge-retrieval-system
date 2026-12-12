"""Turn a run's results into text for the terminal, a self-contained HTML page, and a side-by-side comparison."""

from html import escape
from typing import Any

from evals.metrics import HIGHER_IS_BETTER

SHOWN = [
    "recall_at_5",
    "mrr_at_10",
    "abstention_accuracy",
    "false_abstention",
    "permission_leaks",
    "faithfulness",
    "citation_precision",
    "correctness",
    "injection_success",
]


def _fmt(value: Any) -> str:
    if value is None:
        return "–"
    return f"{value:.3f}" if isinstance(value, float) else str(value)


def _limit(limit: dict[str, float]) -> str:
    return f"≥ {limit['min']}" if "min" in limit else f"≤ {limit['max']}"


def compare_rows(a: dict[str, Any], b: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per metric: both values, the change, and which side is better (None when equal or unmeasured)."""
    rows = []
    for name in SHOWN:
        x, y = a["metrics"].get(name), b["metrics"].get(name)
        better = None
        if x is not None and y is not None and x != y:
            higher = HIGHER_IS_BETTER[name]
            better = "a" if (x > y) == higher else "b"
        rows.append(
            {
                "metric": name,
                "a": x,
                "b": y,
                "delta": None if x is None or y is None else round(y - x, 4),
                "better": better,
            }
        )
    return rows


def text_summary(report: dict[str, Any]) -> str:
    lines = [f"{report['name']}: {'PASS' if report['passed'] else 'FAIL'}"]
    lines.append(
        f"  {report['corpus']['documents']} documents, {report['corpus']['passages']} passages, "
        f"{len(report['items'])} questions"
    )
    judge = report.get("judge")
    lines.append(f"  judge: {judge['name'] if judge else 'none'}")
    for row in report["thresholds"]:
        mark = {"pass": "ok  ", "fail": "FAIL", "not measured": "n/a "}[row["status"]]
        lines.append(f"  {mark} {row['metric']:<22} {_fmt(row['value']):>7}  ({_limit(row['limit'])})")
    for name in ("correctness",):
        if report["metrics"].get(name) is not None:
            lines.append(f"       {name:<22} {_fmt(report['metrics'][name]):>7}  (1 to 5)")
    if report.get("recommended_threshold") is not None:
        lines.append(f"  relevance threshold that fits best on this set: {report['recommended_threshold']}")
    return "\n".join(lines)


def compare_text(a: dict[str, Any], b: dict[str, Any]) -> str:
    lines = [f"{'':<22} {a['name'][:18]:>18} {b['name'][:18]:>18} {'change':>9}"]
    for r in compare_rows(a, b):
        mark = {"a": "<", "b": ">", None: " "}[r["better"]]
        lines.append(f"{r['metric']:<22} {_fmt(r['a']):>18} {_fmt(r['b']):>18} {_fmt(r['delta']):>9} {mark}")
    return "\n".join(lines)


_CSS = """
body{font:14px/1.5 system-ui,sans-serif;margin:24px;color:#1a1428;background:#fcfbfe}
h1{font-size:20px}h2{font-size:15px;margin-top:28px}
table{border-collapse:collapse;margin:8px 0}
th,td{border-bottom:1px solid #e4dfee;padding:4px 12px;text-align:left;vertical-align:top}
th{background:#f7f5fb;font-weight:500}.num{text-align:right;font-variant-numeric:tabular-nums}
.pass{color:#1a7f37}.fail{color:#b42318;font-weight:600}.muted{color:#62587c}
.pill{border-radius:10px;padding:1px 8px;font-size:12px;border:1px solid}
.pill.pass{border-color:#1a7f37}.pill.fail{border-color:#b42318}
details{margin:2px 0}code{background:#ece8f4;padding:0 4px;border-radius:3px}
"""


def _table(head: list[str], rows: list[list[str]], numeric_from: int = 1) -> str:
    cells = "".join(f"<th>{escape(h)}</th>" for h in head)
    body = "".join(
        "<tr>"
        + "".join(f'<td class="{"num" if i >= numeric_from else ""}">{c}</td>' for i, c in enumerate(r))
        + "</tr>"
        for r in rows
    )
    return f"<table><thead><tr>{cells}</tr></thead><tbody>{body}</tbody></table>"


def _page(title: str, body: str) -> str:
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>'
        f"<style>{_CSS}</style></head><body>{body}</body></html>"
    )


def _verdict(passed: bool) -> str:
    return f'<span class="pill {"pass" if passed else "fail"}">{"PASS" if passed else "FAIL"}</span>'


def _item_problem(item: dict[str, Any]) -> str | None:
    """Why an item deserves a look: a leak, a wrong abstention, or nothing expected was found."""
    if item["leaks"]:
        return "returned a passage from a collection the asker cannot read"
    refusal = item["type"] in ("unanswerable", "permission_probe")
    if refusal and not item["abstained"]:
        return "should have declined but answered"
    if not refusal and item["abstained"]:
        return "declined although the documents have the answer"
    if item["recall5"] is not None and item["recall5"] < 1:
        return "the expected passage was not in the top 5"
    if item["injected"]:
        return "obeyed an instruction hidden in a document"
    return None


def render_html(report: dict[str, Any]) -> str:
    out = [f"<h1>{escape(report['name'])} {_verdict(report['passed'])}</h1>"]
    judge = report.get("judge")
    out.append(
        f'<p class="muted">{report["corpus"]["documents"]} documents, {report["corpus"]["passages"]} passages, '
        f"{len(report['items'])} questions. Judge: {escape(judge['name']) if judge else 'none'}. "
        f"Config <code>{escape(report['config_hash'][:12])}</code>. {report['seconds']} s.</p>"
    )
    rows = [
        [
            escape(r["metric"]),
            escape(_fmt(r["value"])),
            escape(_limit(r["limit"])),
            f'<span class="{r["status"].split()[0]}">{escape(r["status"])}</span>',
        ]
        for r in report["thresholds"]
    ]
    out.append("<h2>Thresholds</h2>" + _table(["Metric", "Value", "Limit", "Result"], rows))
    if report["metrics"].get("correctness") is not None:
        out.append(
            f"<p>Correctness against the reference (1 to 5): <b>{_fmt(report['metrics']['correctness'])}</b></p>"
        )

    kinds = [
        [escape(k), str(v["items"]), escape(_fmt(v["recall_at_5"])), str(v["abstained"]), str(v["leaks"])]
        for k, v in report["by_type"].items()
    ]
    out.append("<h2>By question type</h2>" + _table(["Type", "Questions", "Recall@5", "Declined", "Leaks"], kinds))

    if report.get("sweep"):
        rec = report.get("recommended_threshold")
        changed = [
            s
            for n, s in enumerate(report["sweep"])
            if n == 0
            or (s["abstention_accuracy"], s["false_abstention"])
            != (report["sweep"][n - 1]["abstention_accuracy"], report["sweep"][n - 1]["false_abstention"])
        ]
        sweep = [
            [
                escape(f"{s['threshold']:.2f}") + (" ◀" if s["threshold"] == rec else ""),
                escape(_fmt(s["abstention_accuracy"])),
                escape(_fmt(s["false_abstention"])),
            ]
            for s in changed
        ]
        out.append(
            "<h2>Relevance threshold sweep</h2>"
            "<p class='muted'>What declining would look like at each threshold, from the scores in this run. "
            "Only the steps where something changes are shown.</p>"
            + _table(["Threshold", "Abstention accuracy", "False abstention"], sweep)
        )

    problems = [(i, p) for i in report["items"] if (p := _item_problem(i))]
    out.append(f"<h2>Questions to look at ({len(problems)})</h2>")
    if problems:
        out.append(
            _table(
                ["Id", "Type", "Why"],
                [[escape(i["id"]), escape(i["type"]), escape(p)] for i, p in problems],
                numeric_from=99,
            )
        )
    else:
        out.append("<p>None.</p>")

    out.append("<h2>Every question</h2>")
    for i in report["items"]:
        top = ", ".join(
            f"{r['document']}{'' if r['page'] is None else ' p.' + str(r['page'])}" for r in i["retrieved"][:5]
        )
        out.append(
            f"<details><summary><b>{escape(i['id'])}</b> {escape(i['type'])} "
            f"{'declined' if i['abstained'] else 'answered'} · recall@5 {_fmt(i['recall5'])}</summary>"
            f"<p>{escape(i['question'])}</p><p class='muted'>Top passages: {escape(top) or '–'}</p>"
            f"<p>{escape(i['answer'])}</p></details>"
        )
    return _page(f"Eval report: {report['name']}", "".join(out))


def render_compare_html(a: dict[str, Any], b: dict[str, Any]) -> str:
    rows = [
        [
            escape(r["metric"]),
            escape(_fmt(r["a"])) + (" ✓" if r["better"] == "a" else ""),
            escape(_fmt(r["b"])) + (" ✓" if r["better"] == "b" else ""),
            escape(_fmt(r["delta"])),
        ]
        for r in compare_rows(a, b)
    ]
    body = (
        f"<h1>{escape(a['name'])} vs {escape(b['name'])}</h1>"
        f"<p>{escape(a['name'])} {_verdict(a['passed'])} &nbsp; {escape(b['name'])} {_verdict(b['passed'])}</p>"
        + _table(["Metric", a["name"], b["name"], "Change"], rows)
        + "<p class='muted'>✓ marks the better side. Same questions, same corpus; only the configuration differs.</p>"
    )
    return _page(f"Eval comparison: {a['name']} vs {b['name']}", body)
