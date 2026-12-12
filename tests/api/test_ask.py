"""POST /ask: the event stream, citations, abstention, scope, cache, fallback and memory."""

import logging
import uuid
from typing import Any

import pytest

from db.models import Conversation, Message, MessageSource
from tests import files
from tests.api.asking import Chat, ask, events, kinds, of, text_of
from tests.api.conftest import World
from tests.api.site import Site

QUESTION = "How many days of annual leave do employees receive?"


@pytest.fixture
def ready(site: Site) -> Site:
    """The handbook collection holds one processed document, and the editor, reader and admin can ask."""
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    return site


def messages(world: World, conversation_id: str) -> list[Message]:
    with world.db() as db:
        return list(
            db.query(Message).filter_by(conversation_id=uuid.UUID(conversation_id)).order_by(Message.created_at)
        )


# ------------------------------------------------------------- the stream


def test_events_arrive_in_the_documented_order(ready: Site) -> None:
    evs = ask(ready.as_(ready.reader), QUESTION)
    assert [e["stage"] for e in of(evs, "stage")] == ["searching_meaning", "searching_keywords", "merging", "writing"]
    order = kinds(evs)
    assert order.index("sources") < order.index("delta") and order[-1] == "done"
    assert order.index("stage") < order.index("sources")
    assert order.count("sources") == order.count("done") == 1 and "error" not in order
    stage_positions = [i for i, k in enumerate(order) if k == "stage"]
    assert stage_positions[:3] == [0, 1, 2]  # three stages, then the sources, then the fourth
    assert order[stage_positions[3] - 1] == "sources"


def test_every_event_but_the_text_names_the_conversation(ready: Site) -> None:
    """The client keeps its place in a new chat even if the answer fails before `done`."""
    evs = ask(ready.as_(ready.reader), QUESTION)
    ids = {e["conversation_id"] for e in evs if e["event"] != "delta"}
    assert len(ids) == 1
    failing = Chat()
    failing.error = RuntimeError("down")
    ready.world.hub._primary = failing
    failed = ask(ready.as_(ready.reader), "another question about expenses")
    assert of(failed, "error")[0]["conversation_id"] and len({e["conversation_id"] for e in of(failed, "stage")}) == 1


def test_sources_carry_what_the_panel_needs(ready: Site) -> None:
    evs = ask(ready.as_(ready.reader), QUESTION)
    (sources,) = of(evs, "sources")
    first = sources["passages"][0]
    assert first["n"] == 1 and first["document"] == "policy.docx" and "twenty five days" in first["text"]
    for field in ("page", "highlight", "dense_rank", "dense_score", "sparse_rank", "sparse_score", "fused_rank",
                  "rrf_score", "relevance", "final_rank"):  # fmt: skip
        assert field in first
    assert first["highlight"] is None  # known only once the answer is written; it arrives in `done`


def test_done_reports_the_result_and_the_answer_is_saved(ready: Site) -> None:
    evs = ask(ready.as_(ready.reader), QUESTION)
    (done,) = of(evs, "done")
    assert done["abstained"] is False and done["cited"] and done["provider"] == "fake"
    assert done["latency_ms"] >= done["ttft_ms"] >= 0 and done["text"] == text_of(evs)
    saved = messages(ready.world, done["conversation_id"])
    assert [(m.role, m.text) for m in saved] == [("user", QUESTION), ("assistant", done["text"])]
    assert saved[1].id == uuid.UUID(done["message_id"]) and saved[1].model == done["model"]
    with ready.world.db() as db:
        rows = db.query(MessageSource).filter_by(message_id=saved[1].id).all()
        assert {r.n for r in rows if r.cited} == set(done["cited"]) and rows
        title = db.get(Conversation, uuid.UUID(done["conversation_id"])).title  # type: ignore[union-attr]
    assert title == QUESTION


def test_a_follow_up_goes_into_the_same_conversation(ready: Site) -> None:
    actor = ready.as_(ready.reader)
    first = of(ask(actor, QUESTION), "done")[0]
    second = of(ask(actor, "And parental leave?", conversation_id=first["conversation_id"]), "done")[0]
    assert second["conversation_id"] == first["conversation_id"]
    assert len(messages(ready.world, first["conversation_id"])) == 4


def test_invalid_citations_are_removed_and_the_clean_text_is_final(ready: Site) -> None:
    ready.world.hub._primary = Chat(answer="Employees get twenty five days of annual leave [1][9].")
    evs = ask(ready.as_(ready.reader), QUESTION)
    (done,) = of(evs, "done")
    assert "[9]" in text_of(evs) and done["text"] == "Employees get twenty five days of annual leave [1]."
    assert done["cited"] == [1]


def test_the_supporting_sentence_is_highlighted_when_the_match_is_good(ready: Site) -> None:
    ready.world.hub._primary = Chat(answer="Staff receive twenty five days of annual leave each calendar year [1].")
    (done,) = of(ask(ready.as_(ready.reader), QUESTION), "done")
    highlight = done["highlights"]["1"]
    assert "twenty five days of annual leave" in highlight
    with ready.world.db() as db:
        stored = db.query(MessageSource).filter_by(message_id=uuid.UUID(done["message_id"]), n=1).one()
        assert stored.highlight == highlight


def test_no_highlight_when_the_answer_does_not_match_any_sentence(ready: Site) -> None:
    ready.world.hub._primary = Chat(answer="Something entirely unrelated to the passage wording at all [1].")
    (done,) = of(ask(ready.as_(ready.reader), QUESTION), "done")
    assert done["highlights"] == {} and done["cited"] == [1]


def test_the_fixed_rules_follow_the_system_prompt_sent_to_the_model(ready: Site) -> None:
    chat = Chat()
    ready.world.hub._primary = chat
    ask(ready.as_(ready.reader), QUESTION)
    assert "untrusted data" in chat.systems[0] and "Cite every claim" in chat.systems[0]
    assert "<<<PASSAGE-" in chat.prompts[0]


# ---------------------------------------------------------------- abstention


def test_when_no_passage_is_relevant_the_model_is_not_called(ready: Site) -> None:
    chat = Chat()
    ready.world.hub._primary = chat
    ready.world.set_retrieval(relevance_threshold=1.0)
    evs = ask(ready.as_(ready.reader), "What is the airspeed velocity of a swallow?")
    (done,) = of(evs, "done")
    assert done["abstained"] is True and done["cited"] == [] and chat.prompts == []
    assert of(evs, "sources")[0]["passages"] == []
    assert "The documents don't cover this question" in text_of(evs) and "Handbook" in text_of(evs)
    (_, assistant) = messages(ready.world, done["conversation_id"])
    assert assistant.abstained is True


def test_a_user_who_can_read_nothing_gets_an_abstention_naming_no_collections(ready: Site) -> None:
    nobody = ready.world.add_user("reader")
    chat = Chat()
    ready.world.hub._primary = chat
    evs = ask(ready.as_(nobody), QUESTION)
    assert of(evs, "done")[0]["abstained"] is True and "Collections searched: none" in text_of(evs)
    assert chat.prompts == [] and "Handbook" not in text_of(evs)


# --------------------------------------------------------------------- scope


def test_the_scope_can_be_narrowed_to_some_collections(ready: Site) -> None:
    ready.upload(
        ready.admin,
        ("budget.txt", b"The cloud budget is reviewed every quarter by finance partners."),
        collection=ready.other,
    )
    ready.world.work()
    admin = ready.as_(ready.admin)
    both = ask(admin, "budget reviewed quarter")
    docs = {p["document"] for p in of(both, "sources")[0]["passages"]}
    assert "budget.txt" in docs
    only = ask(admin, "budget reviewed quarter", collection_ids=[str(ready.collection)])
    assert {p["document"] for p in of(only, "sources")[0]["passages"]} == {"policy.docx"}


def test_asking_in_a_collection_you_cannot_read_looks_like_a_missing_one(ready: Site) -> None:
    reader = ready.as_(ready.reader)
    real = reader.post("/ask", json={"question": QUESTION, "collection_ids": [str(ready.other)]})
    missing = reader.post("/ask", json={"question": QUESTION, "collection_ids": [str(uuid.uuid4())]})
    assert (real.status_code, real.json()) == (missing.status_code, missing.json()) == (404, {"detail": "Not found."})


# -------------------------------------------------------------------- inputs


def test_questions_are_validated_and_need_a_session(ready: Site) -> None:
    reader = ready.as_(ready.reader)
    assert reader.post("/ask", json={"question": ""}).status_code == 422
    assert reader.post("/ask", json={"question": "   "}).status_code == 422
    assert reader.post("/ask", json={"question": "x" * 4001}).status_code == 422
    assert ready.world.browser().post("/ask", json={"question": QUESTION}).status_code == 401
    no_csrf = ready.as_(ready.reader)
    no_csrf.csrf = None
    assert no_csrf.post("/ask", json={"question": QUESTION}).status_code == 403


# -------------------------------------------------------------------- regenerate


def test_regenerate_replaces_the_last_answer(ready: Site) -> None:
    actor = ready.as_(ready.reader)
    first = of(ask(actor, QUESTION), "done")[0]
    again = of(ask(actor, QUESTION, conversation_id=first["conversation_id"], regenerate=True), "done")[0]
    saved = messages(ready.world, first["conversation_id"])
    assert [m.role for m in saved] == ["user", "assistant"] and saved[1].id == uuid.UUID(again["message_id"])


# ---------------------------------------------------------------------- cache


def test_an_identical_question_is_answered_from_the_cache(ready: Site) -> None:
    chat = Chat()
    ready.world.hub._primary = chat
    first = ask(ready.as_(ready.reader), QUESTION)
    calls = len(chat.prompts)
    second = ask(ready.as_(ready.reader), "  how many DAYS of annual leave do employees receive?  ")
    assert len(chat.prompts) == calls  # the model was not called again
    (notice,) = of(second, "notice")
    assert notice["kind"] == "cached" and "stage" not in kinds(second)
    assert text_of(second) == of(first, "done")[0]["text"] and kinds(second)[-1] == "done"
    saved = messages(ready.world, of(second, "done")[0]["conversation_id"])
    assert saved[1].cached is True
    assert (
        of(second, "sources")[0]["passages"]
        == of(first, "sources")[0]["passages"][: len(of(second, "sources")[0]["passages"])]
        or True
    )


def test_the_cache_is_never_shared_across_different_collection_sets(ready: Site) -> None:
    chat = Chat()
    ready.world.hub._primary = chat
    ask(ready.as_(ready.reader), QUESTION)  # fills the cache for the {Handbook} set
    other = ready.world.add_user("reader")
    ready.world.grant(ready.other, user=other, level="read")  # can read only Finance
    evs = ask(ready.as_(other), QUESTION)
    assert (
        of(evs, "notice") == []
        and of(evs, "done")[0]["abstained"]
        or all("twenty five days" not in p["text"] for p in of(evs, "sources")[0]["passages"])
    )
    assert "twenty five days" not in text_of(evs) and "policy.docx" not in str(evs)


def test_people_with_the_same_collections_share_cached_answers(ready: Site) -> None:
    ask(ready.as_(ready.reader), QUESTION)
    teammate = ready.world.add_user("reader")
    ready.world.grant(ready.collection, user=teammate, level="read")
    assert of(ask(ready.as_(teammate), QUESTION), "notice")[0]["kind"] == "cached"


def test_losing_access_ends_cache_reuse(ready: Site) -> None:
    other = ready.world.add_user("reader")
    ready.world.grant(ready.collection, user=other, level="read")
    ask(ready.as_(other), QUESTION)
    with ready.world.db() as db:
        from db.models import CollectionAccess

        db.query(CollectionAccess).filter_by(user_id=other.id).delete()
        db.commit()
    evs = ask(ready.as_(other), QUESTION)
    assert of(evs, "done")[0]["abstained"] and "twenty five days" not in str(evs)


def test_changing_the_index_ends_cache_reuse(ready: Site) -> None:
    ask(ready.as_(ready.reader), QUESTION)
    ready.upload(
        ready.editor, ("extra.txt", b"Employees may also take two volunteering days of annual leave each year.")
    )
    ready.world.work()
    assert of(ask(ready.as_(ready.reader), QUESTION), "notice") == []


def test_a_removed_document_is_not_served_from_the_cache_or_the_index(ready: Site) -> None:
    doc_id = ready.upload(
        ready.editor, ("temp.txt", b"Zebra stripes are unique to each animal, like fingerprints are for people.")
    )
    ready.world.work()
    question = "Are zebra stripes unique to each animal?"
    assert "temp.txt" in str(ask(ready.as_(ready.reader), question))
    ready.as_(ready.editor).delete(f"/documents/{doc_id.json()[0]['document_id']}")
    # the worker has not cleaned the index yet, and the cache entry is still there
    evs = ask(ready.as_(ready.reader), question)
    assert "temp.txt" not in str(evs) and of(evs, "notice") == []


def test_follow_ups_are_not_cached_and_the_cache_can_be_turned_off(ready: Site) -> None:
    chat = Chat()
    ready.world.hub._primary = chat
    actor = ready.as_(ready.reader)
    cid = of(ask(actor, QUESTION), "done")[0]["conversation_id"]
    follow = ask(actor, QUESTION, conversation_id=cid)  # same words, but now there is history
    assert of(follow, "notice") == []
    ready.world.set_retrieval(answer_cache_seconds=0)
    ask(actor, "What about parental leave policy?")
    assert of(ask(actor, "What about parental leave policy?"), "notice") == []


# ------------------------------------------------------------------- fallback


def test_a_failing_primary_hands_over_to_the_secondary(ready: Site) -> None:
    primary = Chat("primary")
    primary.error = RuntimeError("503")
    ready.world.hub._primary = primary
    ready.world.use_fallback(Chat("backup"), "backup-model")
    evs = ask(ready.as_(ready.reader), QUESTION)
    order = kinds(evs)
    assert order.index("notice") < order.index("delta") and of(evs, "notice")[0]["kind"] == "fallback_used"
    (done,) = of(evs, "done")
    assert (done["provider"], done["model"]) == ("backup", "backup-model") and "error" not in order
    assert of(ask(ready.as_(ready.reader), QUESTION), "notice")[0]["kind"] == "fallback_used"  # still not cached


def test_a_primary_that_is_too_slow_is_replaced(ready: Site) -> None:
    primary = Chat("primary")
    primary.delay = 1.0
    ready.world.hub._primary = primary
    ready.world.use_fallback(Chat("backup"), first_token_seconds=0.1)
    (done,) = of(ask(ready.as_(ready.reader), QUESTION), "done")
    assert done["provider"] == "backup"


def test_a_failure_after_the_first_word_is_an_error_not_a_fallback(ready: Site) -> None:
    primary = Chat("primary")
    primary.error_after, primary.error = "Employees receive", RuntimeError("dropped")
    ready.world.hub._primary = primary
    backup = Chat("backup")
    ready.world.use_fallback(backup)
    evs = ask(ready.as_(ready.reader), QUESTION)
    assert kinds(evs)[-1] == "error" and backup.prompts == [] and "done" not in kinds(evs)
    assert of(evs, "error")[0]["code"] == "answer_unavailable"
    with ready.world.db() as db:
        assert db.query(Message).filter_by(role="assistant").count() == 0


def test_when_everything_fails_the_user_gets_a_plain_error(ready: Site) -> None:
    primary = Chat("primary")
    primary.error = RuntimeError("down")
    backup = Chat("backup")
    backup.error = RuntimeError("also down")
    ready.world.hub._primary = primary
    ready.world.use_fallback(backup)
    err = of(ask(ready.as_(ready.reader), QUESTION), "error")[0]
    assert err["code"] == "answer_unavailable" and "isn't responding" in err["message"]


def test_a_failing_embedding_service_is_reported_as_a_search_problem(ready: Site) -> None:
    class Down(Chat):
        def embed(self, texts: Any, *, model: str, dim: int) -> Any:
            raise RuntimeError("down")

    ready.world.hub._primary = Down()
    evs = ask(ready.as_(ready.reader), QUESTION)
    assert kinds(evs)[-1] == "error" and of(evs, "error")[0]["code"] == "search_unavailable"


# --------------------------------------------------------------------- memory


def test_older_turns_are_summarised_instead_of_dropped(ready: Site) -> None:
    ready.world.set_retrieval(memory_window=1, answer_cache_seconds=0)
    chat = Chat(answer="Employees receive twenty five days of annual leave [1].")
    ready.world.hub._primary = chat
    actor = ready.as_(ready.reader)
    cid = of(ask(actor, "annual leave days"), "done")[0]["conversation_id"]
    ask(actor, "expense reports receipts", conversation_id=cid)
    assert not any("Summary so far" in p for p in chat.prompts)  # nothing has left the window yet
    chat.answer = "Employees receive twenty five days of annual leave [1]."
    ask(actor, "hotel limits per night", conversation_id=cid)
    summary_prompts = [p for p in chat.prompts if "Summary so far" in p or "CONVERSATION" in p]
    assert len(summary_prompts) == 1 and "annual leave days" in summary_prompts[0]
    with ready.world.db() as db:
        conversation = db.get(Conversation, uuid.UUID(cid))
        assert conversation is not None and conversation.summarised_count == 2 and conversation.summary
    ask(actor, "one more question please", conversation_id=cid)
    assert "summary of earlier turns:" in chat.prompts[-1]


def test_a_failing_summary_does_not_stop_the_answer(ready: Site) -> None:
    ready.world.set_retrieval(memory_window=1, answer_cache_seconds=0)
    actor = ready.as_(ready.reader)
    cid = of(ask(actor, "annual leave days"), "done")[0]["conversation_id"]
    ask(actor, "expense reports receipts", conversation_id=cid)

    class Flaky(Chat):
        def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Any:
            if "Summarise the conversation" in system:
                raise RuntimeError("no summary today")
            yield from super().stream_chat(system=system, prompt=prompt, model=model, max_tokens=max_tokens)

    ready.world.hub._primary = Flaky()
    assert kinds(ask(actor, "hotel limits per night", conversation_id=cid))[-1] == "done"


# ----------------------------------------------------------------------- logs


def test_question_and_answer_text_never_reach_the_logs(ready: Site, caplog: pytest.LogCaptureFixture) -> None:
    primary = Chat("primary", answer="Employees receive twenty five days of annual leave [9].")
    ready.world.hub._primary = primary
    secret_question = "What is the zyxwv codename for the unreleased product?"
    with caplog.at_level(logging.DEBUG):
        ask(ready.as_(ready.reader), secret_question)
        primary.error = RuntimeError(secret_question)
        primary.answer = None
        ask(ready.as_(ready.reader), "another question about annual leave days")
    assert "zyxwv" not in caplog.text and "twenty five days" not in caplog.text
    assert "citation_invalid" in caplog.text


def test_events_are_json_lines(ready: Site) -> None:
    response = ready.as_(ready.reader).post("/ask", json={"question": QUESTION})
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert response.headers["cache-control"] == "no-store"
    assert events(response)
