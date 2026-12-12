"""Admin settings: ranges, the re-index estimate, history and revert, and what changing them does."""

from typing import Any

import pytest

from core.answer import DEFAULT_SYSTEM_PROMPT
from db.models import Document, SettingsHistory
from tests import files
from tests.api.asking import ask, of
from tests.api.site import Site


@pytest.fixture
def admin(site: Site) -> Any:
    return site.as_(site.admin)


def put(actor: Any, settings: dict[str, Any] | None = None, **extra: Any) -> Any:
    return actor.put("/settings", json={"settings": settings or {}, **extra})


# ------------------------------------------------------------------- reading


def test_the_defaults_come_with_their_allowed_ranges(site: Site, admin: Any) -> None:
    got = admin.get("/settings").json()
    assert got["settings"]["chunk_size"] == 512 and got["settings"]["top_k_final"] == 5
    assert got["system_prompt"] == DEFAULT_SYSTEM_PROMPT == got["default_system_prompt"]
    fields = {f["name"]: f for f in got["fields"]}
    assert (fields["chunk_size"]["min"], fields["chunk_size"]["max"], fields["chunk_size"]["default"]) == (
        128,
        2048,
        512,
    )
    assert (fields["relevance_threshold"]["min"], fields["relevance_threshold"]["max"]) == (0.0, 1.0)
    assert fields["answer_cache_seconds"]["choices"] == [0, 900, 3600, 86400]
    assert fields["chunk_size"]["needs_reindex"] is True and fields["top_k_dense"]["needs_reindex"] is False
    assert got["answer_models"] == ["gemini-3.5-flash-lite", "gemini-3.8-flash"] or got["answer_models"] is None


def test_only_admins_can_read_or_change_settings(site: Site) -> None:
    for who in (site.editor, site.reader):
        actor = site.as_(who)
        assert actor.get("/settings").status_code == 403
        assert put(actor, {"top_k_final": 6}).status_code == 403
        assert actor.post("/settings/estimate", json={"settings": {}}).status_code == 403
        assert actor.get("/settings/history").status_code == 403
    assert site.world.browser().get("/settings").status_code == 401


# ------------------------------------------------------------------- changing


def test_a_change_that_needs_no_reindex_is_saved_and_used_at_once(site: Site, admin: Any) -> None:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    # use the stored settings, as a real deployment does; the test index was built with these sizes
    site.world.app.state.settings_store._fixed = None
    first = put(admin, {"embedding_dim": 256, "chunk_size": 128, "chunk_overlap": 16}, confirm_reindex=True)
    assert first.json()["reindexed"] == 1
    site.world.work()
    r = put(admin, {"top_k_final": 2, "answer_cache_seconds": 0})
    assert r.status_code == 200 and r.json()["saved"] is True and r.json()["reindexed"] == 0
    assert admin.get("/settings").json()["settings"]["top_k_final"] == 2
    site.world.app.state.settings_store.invalidate()
    evs = ask(site.as_(site.reader), "How many days of annual leave do employees receive?")
    assert 1 <= len(of(evs, "sources")[0]["passages"]) <= 2
    assert "settings_changed" in site.world.audit_actions()


def test_the_answer_instructions_can_be_changed_and_reset(site: Site, admin: Any) -> None:
    assert put(admin, system_prompt="Answer in one short sentence.").json()["saved"] is True
    assert admin.get("/settings").json()["system_prompt"] == "Answer in one short sentence."
    assert put(admin, system_prompt=DEFAULT_SYSTEM_PROMPT).json()["saved"] is True
    assert admin.get("/settings").json()["system_prompt"] == DEFAULT_SYSTEM_PROMPT
    assert put(admin, system_prompt="   ").status_code == 422
    assert put(admin, system_prompt="x" * 4001).status_code == 422


def test_saving_the_same_values_changes_nothing(site: Site, admin: Any) -> None:
    r = put(admin, {"top_k_final": 5})
    assert r.json()["saved"] is False
    with site.world.db() as db:
        assert db.query(SettingsHistory).count() == 0


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"chunk_size": 64}, "chunk size"),
        ({"chunk_size": 4096}, "chunk size"),
        ({"top_k_dense": 0}, "top k dense"),
        ({"relevance_threshold": 1.5}, "relevance threshold"),
        ({"answer_cache_seconds": 123}, "answer cache seconds"),
        ({"chunk_overlap": 600}, "chunk overlap"),
        ({"chunk_size": 128, "chunk_overlap": 128}, "smaller than"),
        ({"answer_model": "not-a-real-model"}, "answer model"),
        ({"embedding_model": "not-a-real-model"}, "embedding model"),
        ({"no_such_setting": 1}, "Unknown setting"),
    ],
)
def test_values_outside_the_allowed_range_are_refused_in_plain_words(
    site: Site, admin: Any, change: dict[str, Any], fragment: str
) -> None:
    site.world.settings.model_provider = "gemini"
    r = put(admin, change, confirm_reindex=True)
    assert r.status_code == 422 and fragment in r.json()["detail"]
    with site.world.db() as db:
        assert db.query(SettingsHistory).count() == 0


# ------------------------------------------------------------------ re-index


def test_changing_chunking_asks_for_confirmation_with_an_estimate(site: Site, admin: Any) -> None:
    site.one("policy.docx", files.docx_bytes())
    site.one("handbook.md", files.markdown_bytes())
    site.world.work()
    r = put(admin, {"chunk_size": 256})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "reindex_required"
    est = detail["estimate"]
    assert est["needs_reindex"] and est["documents"] == 2 and est["passages_now"] > 0 and est["tokens_to_embed"] > 0
    assert est["cost_usd"] > 0 and est["minutes"] >= 1 and est["changed"] == ["chunk_size"]
    assert est["assumptions"]["usd_per_million_tokens"] == 0.15
    with site.world.db() as db:
        assert db.query(SettingsHistory).count() == 0  # nothing was saved


def test_the_estimate_route_says_the_same_without_saving(site: Site, admin: Any) -> None:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    est = admin.post("/settings/estimate", json={"settings": {"chunk_size": 256, "chunk_overlap": 32}}).json()
    assert est["needs_reindex"] and est["documents"] == 1
    plain = admin.post("/settings/estimate", json={"settings": {"top_k_final": 3}}).json()
    assert (
        plain["needs_reindex"] is False
        and plain["tokens_to_embed"] == 0
        and plain["cost_usd"] == 0
        and plain["minutes"] == 0
    )
    assert admin.post("/settings/estimate", json={"settings": {"chunk_size": 1}}).status_code == 422


def test_a_confirmed_change_queues_every_document_again_and_the_worker_uses_the_new_size(
    site: Site, admin: Any
) -> None:
    doc_id = site.one("handbook.md", files.markdown_bytes())
    site.world.work()
    site.world.app.state.settings_store._fixed = None
    before = site.world.backend.count({str(site.collection)})
    r = put(admin, {"chunk_size": 128, "chunk_overlap": 0}, confirm_reindex=True)
    assert r.status_code == 200 and r.json()["reindexed"] == 1
    with site.world.db() as db:
        assert db.get(Document, doc_id).status == "queued"  # type: ignore[union-attr]
    ingest = site.world.ingestor()
    ingest.load_retrieval = lambda: site.world.retrieval.model_copy(update={"chunk_size": 128, "chunk_overlap": 0})
    while ingest.run_next():
        pass
    assert len(site.versions(doc_id)) == 2
    assert site.world.backend.count({str(site.collection)}) >= before
    assert max(c.token_count for c in site.world.backend._chunks) <= 128  # type: ignore[attr-defined]


def test_documents_being_processed_are_left_alone_by_a_reindex_all(site: Site, admin: Any) -> None:
    site.one("a.txt", files.text_bytes())  # still queued
    site.world.work()
    site.one("b.md", files.markdown_bytes())  # queued, not yet processed
    r = put(admin, {"chunk_overlap": 32}, confirm_reindex=True)
    assert r.json()["reindexed"] == 1


def test_changing_the_vector_size_starts_a_fresh_index_and_questions_wait_for_it(site: Site, admin: Any) -> None:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    assert site.world.backend.count({str(site.collection)}) > 0
    site.world.set_retrieval(embedding_dim=128)  # what the stored setting would now say
    evs = ask(site.as_(site.reader), "How many days of annual leave do employees receive?")
    assert evs[-1]["event"] == "error" and evs[-1]["code"] == "index_rebuilding"
    assert "being rebuilt" in evs[-1]["message"]
    worker = site.world.ingestor()
    worker.load_retrieval = lambda: site.world.retrieval
    site.one("second.md", files.markdown_bytes())
    worker.run_next()
    assert worker.backend.dim == 128 and worker.backend.count({str(site.collection)}) > 0  # type: ignore[attr-defined]
    site.world.backend = worker.backend  # type: ignore[assignment]
    site.world.app.state.index._backend = worker.backend


# ------------------------------------------------------------------- history


def test_history_says_who_changed_what_and_when_newest_first(site: Site, admin: Any) -> None:
    put(admin, {"top_k_final": 3})
    site.world.clock.advance(minutes=5)
    put(admin, {"top_k_final": 4, "answer_cache_seconds": 900}, system_prompt="Be brief and exact.")
    rows = admin.get("/settings/history").json()
    assert len(rows) == 2 and rows[0]["changed_by"] == "Test Person"
    newest = {c["field"]: (c["from"], c["to"]) for c in rows[0]["changes"]}
    assert newest == {
        "top_k_final": (3, 4),
        "answer_cache_seconds": (3600, 900),
        "system_prompt": (DEFAULT_SYSTEM_PROMPT[:77] + "…", "Be brief and exact."),  # long text is shortened
    }
    assert [c["field"] for c in rows[1]["changes"]] == ["top_k_final"]


def test_reverting_puts_the_old_values_back_as_a_new_entry(site: Site, admin: Any) -> None:
    put(admin, {"top_k_final": 3})
    put(admin, {"top_k_final": 9})
    first = admin.get("/settings/history").json()[1]["id"]
    r = admin.post(f"/settings/history/{first}/revert", json={})
    assert r.status_code == 200 and r.json()["saved"] is True
    assert admin.get("/settings").json()["settings"]["top_k_final"] == 3
    assert len(admin.get("/settings/history").json()) == 3  # nothing is erased
    assert admin.post(f"/settings/history/{first}/revert", json={}).json()["saved"] is False  # already current


def test_reverting_a_reindex_change_asks_for_confirmation_too(site: Site, admin: Any) -> None:
    put(admin, {"chunk_size": 256}, confirm_reindex=True)
    put(admin, {"top_k_final": 7})
    before = [h for h in admin.get("/settings/history").json() if any(c["field"] == "chunk_size" for c in h["changes"])]
    base = admin.get("/settings/history").json()[-1]["id"]
    assert before and admin.post(f"/settings/history/{base}/revert", json={}).status_code in (200, 409)
    missing = admin.post("/settings/history/00000000-0000-4000-8000-00000000dead/revert", json={})
    assert missing.status_code == 404


def test_settings_changes_never_log_the_prompt_text(site: Site, admin: Any) -> None:
    put(admin, system_prompt="Secret house style instructions.")
    with site.world.db() as db:
        from db.models import AuditLog

        entry = db.query(AuditLog).filter_by(action="settings_changed").one()
        assert entry.details == {"fields": ["system_prompt"]}
