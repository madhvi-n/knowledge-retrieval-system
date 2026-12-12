"""Conversations, their sources, feedback and starter questions: owners only, and no stale text."""

import uuid

import pytest

from db.models import CollectionAccess, Feedback
from tests import files
from tests.api.asking import ask, of
from tests.api.site import Site

QUESTION = "How many days of annual leave do employees receive?"
MISSING = uuid.UUID("00000000-0000-4000-8000-00000000dead")


@pytest.fixture
def ready(site: Site) -> Site:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    return site


def first_answer(site: Site, question: str = QUESTION) -> dict:  # type: ignore[type-arg]
    return of(ask(site.as_(site.reader), question), "done")[0]


def test_conversations_are_listed_newest_first_and_can_be_searched(ready: Site) -> None:
    actor = ready.as_(ready.reader)
    ask(actor, "annual leave days")
    ready.world.clock.advance(minutes=5)  # the app stamps conversations with its clock
    ask(actor, "expense receipts deadline")
    titles = [c["title"] for c in actor.get("/conversations").json()]
    assert titles == ["expense receipts deadline", "annual leave days"]
    assert [c["title"] for c in actor.get("/conversations?q=LEAVE").json()] == ["annual leave days"]
    assert actor.get("/conversations?q=%25").json() == []  # a wildcard is just a character


def test_start_rename_and_delete(ready: Site) -> None:
    actor = ready.as_(ready.reader)
    made = actor.post("/conversations", json={}).json()
    assert made["title"] == "New chat"
    assert (
        actor.patch(f"/conversations/{made['id']}", json={"title": "Leave questions"}).json()["title"]
        == "Leave questions"
    )
    assert actor.patch(f"/conversations/{made['id']}", json={"title": ""}).status_code == 422
    assert actor.delete(f"/conversations/{made['id']}").status_code == 204
    assert actor.get(f"/conversations/{made['id']}").status_code == 404


def test_a_conversation_comes_back_with_messages_sources_and_feedback(ready: Site) -> None:
    done = first_answer(ready)
    actor = ready.as_(ready.reader)
    actor.post(f"/messages/{done['message_id']}/feedback", json={"rating": "up"})
    detail = actor.get(f"/conversations/{done['conversation_id']}").json()
    user, answer = detail["messages"]
    assert (user["role"], user["text"], answer["role"]) == ("user", QUESTION, "assistant")
    assert answer["feedback"] == "up" and answer["model"] == done["model"] and answer["abstained"] is False
    first = answer["sources"][0]
    assert first["available"] and first["document"] == "policy.docx" and "twenty five days" in first["text"]
    assert (
        first["chunk_id"]
        and first["n"] == 1
        and first["cited"]
        and first["scores"]["rrf_score"] > 0
        and first["fused_rank"] >= 1
    )


def test_nobody_else_can_see_a_conversation_not_even_an_admin(ready: Site) -> None:
    done = first_answer(ready)
    path = f"/conversations/{done['conversation_id']}"
    other = ready.world.add_user("reader")
    for who in (other, ready.admin, ready.editor):
        actor = ready.as_(who)
        for call in (actor.get(path), actor.patch(path, json={"title": "mine now"}), actor.delete(path)):
            assert call.status_code == 404 and call.json() == {"detail": "Not found."}
        assert actor.get("/conversations").json() == []
    assert ready.as_(ready.reader).get(path).json()["title"] == QUESTION
    stranger = ready.as_(other).post("/ask", json={"question": "hi there", "conversation_id": done["conversation_id"]})
    assert stranger.status_code == 404


def test_sources_of_an_old_answer_are_hidden_once_access_is_lost(ready: Site) -> None:
    done = first_answer(ready)
    with ready.world.db() as db:
        db.query(CollectionAccess).filter_by(user_id=ready.reader.id).delete()
        db.commit()
    answer = ready.as_(ready.reader).get(f"/conversations/{done['conversation_id']}").json()["messages"][1]
    assert answer["text"] == done["text"]  # their own conversation stays
    for source in answer["sources"]:
        assert source["available"] is False
        assert (
            source["text"] is None
            and source["document"] is None
            and source["highlight"] is None
            and source["chunk_id"] is None
        )
        assert "twenty five days" not in str(source)


def test_sources_of_a_removed_document_are_hidden(ready: Site) -> None:
    done = first_answer(ready)
    with ready.world.db() as db:
        from db.models import Document

        doc_id = db.query(Document).one().id
    ready.as_(ready.editor).delete(f"/documents/{doc_id}")
    answer = ready.as_(ready.reader).get(f"/conversations/{done['conversation_id']}").json()["messages"][1]
    assert all(not s["available"] and s["text"] is None for s in answer["sources"])


def test_feedback_is_saved_and_updated(ready: Site) -> None:
    done = first_answer(ready)
    actor = ready.as_(ready.reader)
    url = f"/messages/{done['message_id']}/feedback"
    assert (
        actor.post(
            url, json={"rating": "down", "reason": "outdated", "comment": "The policy changed in May."}
        ).status_code
        == 204
    )
    assert actor.post(url, json={"rating": "down", "reason": "wrong"}).status_code == 204
    with ready.world.db() as db:
        (row,) = db.query(Feedback).all()
        assert (row.rating, row.reason, row.comment) == ("down", "wrong", None)
    actor.post(url, json={"rating": "up", "reason": "wrong"})
    with ready.world.db() as db:
        (row,) = db.query(Feedback).all()
        assert (row.rating, row.reason) == ("up", None)  # a reason only goes with a thumbs down


def test_feedback_is_validated_and_limited_to_the_owner(ready: Site) -> None:
    done = first_answer(ready)
    actor = ready.as_(ready.reader)
    url = f"/messages/{done['message_id']}/feedback"
    assert actor.post(url, json={"rating": "meh"}).status_code == 422
    assert actor.post(url, json={"rating": "down", "reason": "rude"}).status_code == 422
    assert actor.post(url, json={"rating": "up", "comment": "x" * 2001}).status_code == 422
    assert actor.post(f"/messages/{MISSING}/feedback", json={"rating": "up"}).status_code == 404
    detail = actor.get(f"/conversations/{done['conversation_id']}").json()
    assert actor.post(f"/messages/{detail['messages'][0]['id']}/feedback", json={"rating": "up"}).status_code == 404
    for who in (ready.world.add_user("reader"), ready.admin):
        assert ready.as_(who).post(url, json={"rating": "down"}).status_code == 404
    with ready.world.db() as db:
        assert db.query(Feedback).count() == 0


def test_suggestions_come_from_documents_the_user_can_read(ready: Site) -> None:
    mine = ready.as_(ready.reader).get("/suggestions").json()
    assert 1 <= len(mine) <= 3 and all(q.startswith("What does the section") for q in mine)
    assert any("Leave policy" in q or "Expenses" in q for q in mine)
    assert ready.as_(ready.world.add_user("reader")).get("/suggestions").json() == []
    ready.upload(
        ready.admin,
        ("secret.md", b"# Acquisition codename\n\n" + b"The finance team keeps this plan private for now. " * 4),
        collection=ready.other,
    )
    ready.world.work()
    assert "codename" not in str(ready.as_(ready.reader).get("/suggestions").json())
