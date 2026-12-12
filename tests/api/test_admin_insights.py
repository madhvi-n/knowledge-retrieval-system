"""Admin usage, quality and audit views, and the usage events that feed them."""

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from api.config import Settings
from core.chunking import count_tokens
from db.models import (
    AuditLog,
    EvalRun,
    Feedback,
    Message,
    MessageSource,
    UsageEvent,
)
from tests import files
from tests.api.asking import ask, of
from tests.api.conftest import Person, World
from tests.api.site import Site

PRICES = '{"gemini-3.5-flash-lite": [10.0, 20.0], "gemini-embedding-001": [1.0, 0.0]}'
QUESTION = "How many days of annual leave do employees receive?"
ENDPOINTS = ["/admin/usage", "/admin/usage/export.csv", "/admin/quality", "/admin/audit"]
HEADER = ["date", "user_email", "kind", "provider", "model", "events", "input_tokens", "output_tokens", "cost_usd"]


@pytest.fixture
def ready(make_world: Any) -> Site:
    world: World = make_world(model_prices_json=PRICES)
    world.clock.now = datetime.now(UTC)  # rows get the database's real time, so the window must match
    site = Site(world)
    site.one("policy.docx", files.docx_bytes())
    world.work()
    return site


def events_of(world: World, kind: str | None = None) -> list[UsageEvent]:
    with world.db() as db:
        q = db.query(UsageEvent).order_by(UsageEvent.created_at)
        return list(q.filter_by(kind=kind) if kind else q)


# ------------------------------------------------------------------ roles


@pytest.mark.parametrize("url", ENDPOINTS)
def test_only_admins_may_read(ready: Site, url: str) -> None:
    assert ready.as_(ready.admin).get(url).status_code == 200
    assert ready.as_(ready.editor).get(url).status_code == 403
    assert ready.as_(ready.reader).get(url).status_code == 403
    assert ready.world.browser().get(url).status_code == 401


@pytest.mark.parametrize(
    "url",
    [
        "/admin/usage?days=0",
        "/admin/usage?days=366",
        "/admin/usage/export.csv?days=0",
        "/admin/quality?days=400",
        "/admin/audit?limit=0",
        "/admin/audit?limit=201",
    ],
)
def test_ranges_are_validated(ready: Site, url: str) -> None:
    assert ready.as_(ready.admin).get(url).status_code == 422


# -------------------------------------------------------------- recording


def test_an_answer_records_an_answer_event_and_an_embed_event(ready: Site) -> None:
    evs = ask(ready.as_(ready.reader), QUESTION)
    (done,) = of(evs, "done")
    (answer,) = events_of(ready.world, "answer")
    assert answer.user_id == ready.reader.id and answer.collection_ids == [str(ready.collection)]
    assert answer.provider == done["provider"] and answer.model == done["model"] == "gemini-3.5-flash-lite"
    assert answer.input_tokens > 0 and answer.output_tokens == count_tokens(done["text"])
    assert answer.cost_usd == pytest.approx((answer.input_tokens * 10 + answer.output_tokens * 20) / 1e6)
    embeds = [e for e in events_of(ready.world, "embed") if e.user_id == ready.reader.id]
    assert len(embeds) == 1 and embeds[0].input_tokens == count_tokens(QUESTION) and embeds[0].output_tokens == 0
    assert embeds[0].model == "gemini-embedding-001"
    assert embeds[0].cost_usd == pytest.approx(embeds[0].input_tokens / 1e6)


def test_a_cached_answer_records_no_usage(ready: Site) -> None:
    reader = ready.as_(ready.reader)
    ask(reader, QUESTION)
    before = len(events_of(ready.world))
    assert of(ask(reader, QUESTION), "notice")[0]["kind"] == "cached"
    assert len(events_of(ready.world)) == before


def test_an_abstention_records_no_answer_event(ready: Site) -> None:
    ready.world.set_retrieval(relevance_threshold=1.0)
    (done,) = of(ask(ready.as_(ready.reader), "What is the airspeed of a swallow?"), "done")
    assert done["abstained"] is True
    assert events_of(ready.world, "answer") == []


def test_ingestion_records_an_embed_event_for_the_uploader(ready: Site) -> None:
    (event,) = [e for e in events_of(ready.world, "embed") if e.user_id == ready.editor.id]
    assert event.collection_ids == [str(ready.collection)] and event.output_tokens == 0
    assert event.input_tokens > 0 and event.model == ready.world.retrieval.embedding_model
    assert event.cost_usd == pytest.approx(event.input_tokens / 1e6)


def test_the_price_override_must_be_valid_json() -> None:
    assert Settings(model_prices_json='{"m": [1, 2]}').model_prices == {"m": (1.0, 2.0)}
    with pytest.raises(RuntimeError, match="MODEL_PRICES_JSON"):
        Settings(model_prices_json="nope", secret_key="x" * 32, totp_encryption_key="k").check_startup()


# ------------------------------------------------------------------ usage


def seed_usage(
    world: World, user: Person | None, *, days_ago: int, kind: str = "answer", cost: float = 1.0,
    collections: list[str] | None = None, model: str = "m", tin: int = 100, tout: int = 10,
) -> None:  # fmt: skip
    with world.db() as db:
        db.add(
            UsageEvent(
                user_id=user.id if user else None, collection_ids=collections or [], kind=kind, provider="p",
                model=model, input_tokens=tin, output_tokens=tout, cost_usd=cost,
                created_at=datetime.now(UTC) - timedelta(days=days_ago),
            )
        )  # fmt: skip
        db.commit()


def test_usage_totals_by_day_and_tops(ready: Site) -> None:
    w, admin = ready.world, ready.as_(ready.admin)
    with w.db() as db:
        db.query(UsageEvent).delete()
        db.commit()
    other = str(ready.other)
    seed_usage(w, ready.reader, days_ago=0, cost=2.0, collections=[str(ready.collection), other])
    seed_usage(w, ready.reader, days_ago=2, cost=1.0, collections=[str(ready.collection)])
    seed_usage(w, ready.editor, days_ago=2, kind="embed", cost=0.5, collections=[other], tin=50, tout=0)
    seed_usage(w, ready.editor, days_ago=40, cost=99.0)  # outside the window
    body = admin.get("/admin/usage?days=7").json()
    assert body["days"] == 7 and len(body["by_day"]) == 7
    dates = [r["date"] for r in body["by_day"]]
    assert dates == sorted(dates) and dates[-1] == datetime.now(UTC).date().isoformat()
    assert body["since"] == dates[0]
    assert body["totals"] == {"questions": 2, "input_tokens": 250, "output_tokens": 20, "cost_usd": 3.5}
    zero = [r for r in body["by_day"] if r["questions"] == 0 and r["cost_usd"] == 0]
    assert len(zero) == 5
    assert body["by_day"][-1] == {"date": dates[-1], "questions": 1, "input_tokens": 100, "output_tokens": 10,
                                  "cost_usd": 2.0}  # fmt: skip
    assert body["by_day"][-3]["questions"] == 1 and body["by_day"][-3]["cost_usd"] == 1.5
    assert [(u["email"], u["questions"], u["cost_usd"]) for u in body["top_users"]] == [
        (ready.reader.email, 2, 3.0),
        (ready.editor.email, 0, 0.5),
    ]
    assert body["top_users"][0]["name"] == "Test Person" and body["top_users"][0]["user_id"] == str(ready.reader.id)
    by_coll = {c["name"]: c for c in body["top_collections"]}
    assert by_coll["Handbook"]["cost_usd"] == pytest.approx(2.0)  # 1.0 of the shared event + 1.0
    assert by_coll["Finance"]["cost_usd"] == pytest.approx(1.5)  # 1.0 of the shared event + 0.5
    assert by_coll["Handbook"]["questions"] == 2 and by_coll["Finance"]["questions"] == 1  # 1.5 and 0.5 round up
    assert [c["name"] for c in body["top_collections"]] == ["Handbook", "Finance"]


def test_usage_keeps_only_the_top_five(ready: Site) -> None:
    for i in range(7):
        who = ready.world.add_user("reader")
        seed_usage(ready.world, who, days_ago=0, cost=float(i + 1))
    body = ready.as_(ready.admin).get("/admin/usage").json()
    assert [u["cost_usd"] for u in body["top_users"]] == [7.0, 6.0, 5.0, 4.0, 3.0]


def test_a_real_answer_shows_in_the_usage_view(ready: Site) -> None:
    ask(ready.as_(ready.reader), QUESTION)
    body = ready.as_(ready.admin).get("/admin/usage").json()
    assert body["totals"]["questions"] == 1 and body["totals"]["cost_usd"] > 0
    assert body["by_day"][-1]["questions"] == 1


def test_the_csv_export(ready: Site) -> None:
    w, admin = ready.world, ready.as_(ready.admin)
    with w.db() as db:
        db.query(UsageEvent).delete()
        db.commit()
    seed_usage(w, ready.reader, days_ago=1, cost=1.25)
    seed_usage(w, ready.reader, days_ago=1, cost=0.75, tin=5, tout=1)
    seed_usage(w, ready.admin, days_ago=0, kind="embed", cost=0.1, model="=cmd|' /c calc'!A1")
    seed_usage(w, None, days_ago=0, kind="judge", cost=0.2, model="+sum")
    r = admin.get("/admin/usage/export.csv?days=30")
    assert r.headers["content-type"].startswith("text/csv")
    today = datetime.now(UTC).date().isoformat()
    assert r.headers["content-disposition"] == f'attachment; filename="retriv-usage-{today}.csv"'
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == HEADER
    body = rows[1:]
    assert len(body) == 3
    assert [row[0] for row in body] == sorted(row[0] for row in body)
    merged = next(row for row in body if row[1] == ready.reader.email)
    assert merged[2:5] == ["answer", "p", "m"] and merged[5:] == ["2", "105", "11", "2.0"]
    assert any(row[4] == "'=cmd|' /c calc'!A1" for row in body) and any(
        row[4] == "'+sum" and row[1] == "" for row in body
    )
    assert not any(cell.startswith(("=", "+", "@")) for row in body for cell in row)
    totals = admin.get("/admin/usage?days=30").json()["totals"]
    assert sum(int(row[6]) for row in body) == totals["input_tokens"]
    assert sum(int(row[7]) for row in body) == totals["output_tokens"]
    assert sum(float(row[8]) for row in body) == pytest.approx(totals["cost_usd"])
    assert sum(int(row[5]) for row in body if row[2] == "answer") == totals["questions"]


# ---------------------------------------------------------------- quality


def rate(world: World, message_id: uuid.UUID, user: Person, rating: str, **extra: Any) -> None:
    with world.db() as db:
        db.add(Feedback(message_id=message_id, user_id=user.id, rating=rating, **extra))
        db.commit()


def last_answer(world: World, conversation_id: str) -> Message:
    with world.db() as db:
        return db.query(Message).filter_by(conversation_id=uuid.UUID(conversation_id), role="assistant").one()


def test_quality_with_nothing_yet(ready: Site) -> None:
    body = ready.as_(ready.admin).get("/admin/quality?days=3").json()
    assert body["feedback"] == {"up": 0, "down": 0, "up_share": None, "by_day": body["feedback"]["by_day"]}
    assert len(body["feedback"]["by_day"]) == 3 and body["thumbs_down"] == [] and body["abstained"] == []
    assert body["eval"] is None


def test_feedback_share_and_thumbs_down_details(ready: Site) -> None:
    reader = ready.as_(ready.reader)
    (done,) = of(ask(reader, QUESTION), "done")
    answer = last_answer(ready.world, done["conversation_id"])
    rate(ready.world, answer.id, ready.reader, "down", reason="wrong", comment="Not what the policy says")
    rate(ready.world, answer.id, ready.editor, "up")
    rate(ready.world, answer.id, ready.admin, "up")
    body = ready.as_(ready.admin).get("/admin/quality").json()
    fb = body["feedback"]
    assert (fb["up"], fb["down"], fb["up_share"]) == (2, 1, pytest.approx(0.6667, abs=1e-4))
    assert fb["by_day"][-1]["up"] == 2 and fb["by_day"][-1]["down"] == 1 and fb["by_day"][0] == {
        "date": fb["by_day"][0]["date"], "up": 0, "down": 0}  # fmt: skip
    (item,) = body["thumbs_down"]
    assert item["message_id"] == str(answer.id) and item["question"] == QUESTION and item["answer"] == answer.text
    assert item["reason"] == "wrong" and item["comment"] == "Not what the policy says" and item["user"]
    assert item["when"] and item["sources"]
    first = item["sources"][0]
    assert first["n"] == 1 and first["document"] == "policy.docx" and isinstance(first["cited"], bool)
    assert set(first) == {"n", "document", "page", "cited"}


def test_a_source_whose_document_is_gone_is_labelled(ready: Site) -> None:
    (done,) = of(ask(ready.as_(ready.reader), QUESTION), "done")
    answer = last_answer(ready.world, done["conversation_id"])
    with ready.world.db() as db:
        db.add(MessageSource(message_id=answer.id, n=99, chunk_id=uuid.uuid4(), cited=False))
        db.commit()
    rate(ready.world, answer.id, ready.reader, "down")
    (item,) = ready.as_(ready.admin).get("/admin/quality").json()["thumbs_down"]
    assert item["sources"][-1] == {"n": 99, "document": "(removed document)", "page": None, "cited": False}


def test_thumbs_down_shows_the_latest_twenty(ready: Site) -> None:
    (done,) = of(ask(ready.as_(ready.reader), QUESTION), "done")
    answer = last_answer(ready.world, done["conversation_id"])
    with ready.world.db() as db:
        now = datetime.now(UTC)
        for i in range(22):
            db.add(
                Feedback(message_id=answer.id, user_id=ready.world.add_user().id, rating="down", comment=str(i),
                         created_at=now - timedelta(minutes=30 - i))
            )  # fmt: skip
        db.commit()
    items = ready.as_(ready.admin).get("/admin/quality").json()["thumbs_down"]
    assert len(items) == 20 and items[0]["comment"] == "21" and items[-1]["comment"] == "2"


def test_abstained_questions_are_grouped_ignoring_case_and_spacing(ready: Site) -> None:
    ready.world.set_retrieval(relevance_threshold=1.0, answer_cache_seconds=0)
    reader = ready.as_(ready.reader)
    for q in ("Where is the Moon base?", "where is   the moon BASE?", "Where is the Moon base?", "Who won in 1987?"):
        assert of(ask(reader, q), "done")[0]["abstained"] is True
    items = ready.as_(ready.admin).get("/admin/quality").json()["abstained"]
    assert [(i["question"], i["count"]) for i in items] == [("Where is the Moon base?", 3), ("Who won in 1987?", 1)]
    assert items[0]["last_asked"]


def test_the_latest_eval_run_with_thresholds(ready: Site) -> None:
    thresholds = [
        {"metric": "recall5", "value": 0.9, "limit": {"min": 0.8}, "status": "pass"},
        {"metric": "leaks", "value": 1, "limit": {"max": 0}, "status": "fail"},
        {"metric": "faithfulness", "value": None, "limit": {"min": 0.9}, "status": "not measured"},
    ]
    with ready.world.db() as db:
        db.add(
            EvalRun(
                config_hash="a",
                metrics={"name": "old", "passed": True},
                created_at=datetime.now(UTC) - timedelta(days=2),
            )
        )
        db.add(
            EvalRun(config_hash="b", metrics={"recall5": 0.9, "leaks": 1, "name": "baseline", "passed": False,
                                              "judge": None, "thresholds": thresholds})
        )  # fmt: skip
        db.commit()
    run = ready.as_(ready.admin).get("/admin/quality").json()["eval"]
    assert run["name"] == "baseline" and run["passed"] is False and run["run_id"] and run["created_at"]
    assert run["metrics"] == {"recall5": 0.9, "leaks": 1} and run["thresholds"] == thresholds


def test_an_eval_run_saved_before_thresholds_were_stored_has_none(ready: Site) -> None:
    with ready.world.db() as db:
        db.add(EvalRun(config_hash="a", metrics={"recall5": 0.5, "name": "n", "passed": None}))
        db.commit()
    run = ready.as_(ready.admin).get("/admin/quality").json()["eval"]
    assert run["thresholds"] == [] and run["passed"] is None


def test_save_to_database_keeps_the_thresholds(ready: Site) -> None:
    from sqlalchemy import select

    from evals.run import save_to_database

    rows = [{"metric": "recall5", "value": 0.9, "limit": {"min": 0.8}, "status": "pass"}]
    result = {"config_hash": "h", "metrics": {"recall5": 0.9}, "name": "n", "passed": True, "judge": None,
              "thresholds": rows, "items": []}  # fmt: skip
    run_id = save_to_database(result, ready.world.settings.database_url)
    with ready.world.db() as db:
        run = db.scalars(select(EvalRun).where(EvalRun.id == uuid.UUID(run_id))).one()
    assert run.metrics["thresholds"] == rows and run.metrics["name"] == "n" and run.metrics["recall5"] == 0.9


# ------------------------------------------------------------------ audit


def seed_audit(world: World, rows: list[tuple[str, Person | None, datetime]]) -> None:
    with world.db() as db:
        for action, who, at in rows:
            db.add(AuditLog(action=action, user_id=who.id if who else None, target_type="user", target_id="t1",
                            details={"k": 1}, ip="10.0.0.1", created_at=at))  # fmt: skip
        db.commit()


def test_audit_lists_newest_first_with_user_and_actions(ready: Site) -> None:
    t = datetime(2026, 3, 1, 12, tzinfo=UTC)
    seed_audit(ready.world, [("b_action", ready.admin, t), ("a_action", None, t + timedelta(hours=1)),
                             ("b_action", ready.editor, t + timedelta(hours=2))])  # fmt: skip
    admin = ready.as_(ready.admin)
    body = admin.get("/admin/audit?until=2026-03-31").json()
    assert [i["action"] for i in body["items"]] == ["b_action", "a_action", "b_action"]
    assert {"a_action", "b_action"} <= set(body["actions"]) == set(sorted(body["actions"])) and body[
        "next_before"
    ] is None
    top = body["items"][0]
    assert top["user"] == {"id": str(ready.editor.id), "name": "Test Person", "email": ready.editor.email}
    assert top["target_type"] == "user" and top["target_id"] == "t1" and top["details"] == {"k": 1}
    assert top["ip"] == "10.0.0.1" and top["when"].startswith("2026-03-01T14:00:00")
    assert body["items"][1]["user"] is None


def test_audit_filters(ready: Site) -> None:
    t = datetime(2026, 3, 1, 12, tzinfo=UTC)
    seed_audit(ready.world, [("x_login", ready.admin, t), ("team_created", ready.admin, t + timedelta(days=1)),
                             ("x_login", ready.editor, t + timedelta(days=2)),
                             ("x_login", ready.editor, t + timedelta(days=3))])  # fmt: skip
    admin = ready.as_(ready.admin)

    def get(query: str) -> list[dict[str, Any]]:
        r = admin.get(f"/admin/audit?{query}")
        assert r.status_code == 200, r.text
        return r.json()["items"]

    assert len(get("action=x_login")) == 3
    assert len(get(f"user_id={ready.editor.id}&until=2026-03-31")) == 2
    assert len(get(f"action=x_login&user_id={ready.admin.id}")) == 1
    assert len(get("since=2026-03-03&until=2026-03-31")) == 2
    assert len(get("until=2026-03-02")) == 2  # a date takes in the whole day
    assert len(get("since=2026-03-02&until=2026-03-03")) == 2
    assert len(get("since=2026-03-02T13:00:00Z&until=2026-03-31")) == 2
    assert len(get("until=2026-03-02T11:00:00%2B00:00")) == 1
    assert admin.get("/admin/audit?since=yesterday").status_code == 422
    assert "since" in admin.get("/admin/audit?since=yesterday").json()["detail"]
    assert admin.get("/admin/audit?until=2026-13-45").status_code == 422
    assert admin.get("/admin/audit?before=soon").status_code == 422
    assert admin.get("/admin/audit?user_id=not-a-uuid").status_code == 422


def test_audit_pages_with_next_before(ready: Site) -> None:
    t = datetime(2026, 3, 1, 12, tzinfo=UTC)
    seed_audit(ready.world, [(f"act{i}", ready.admin, t + timedelta(minutes=i)) for i in range(5)])
    admin = ready.as_(ready.admin)
    seen: list[str] = []
    before = None
    for expected_more in (True, True, False):
        params = {"limit": 2, **({"before": before} if before else {})}
        body = admin.get("/admin/audit", params={**params, "until": "2026-03-31"}).json()
        seen += [i["action"] for i in body["items"]]
        before = body["next_before"]
        assert (before is not None) is expected_more
    assert seen == ["act4", "act3", "act2", "act1", "act0"]


def test_reading_the_audit_log_is_not_audited_and_other_actions_still_are(ready: Site) -> None:
    admin = ready.as_(ready.admin)
    before = ready.world.audit_actions()
    for url in ENDPOINTS:
        admin.get(url)
    assert ready.world.audit_actions() == before
    admin.post("/admin/teams", json={"name": "Ops"})
    assert ready.world.audit_actions()[-1] == "team_created"
    assert "team_created" in admin.get("/admin/audit").json()["actions"]
