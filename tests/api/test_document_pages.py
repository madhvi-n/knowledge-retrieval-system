"""What the Documents page and the document detail page read, and restoring an earlier version."""

import uuid

import pytest

from tests import files
from tests.api.site import Site, attach


@pytest.fixture
def ready(site: Site) -> Site:
    site.one("guide.pdf", files.pdf_bytes())
    site.world.work()
    return site


def detail(site: Site, doc_id: str, who: object = None) -> dict:  # type: ignore[type-arg]
    return site.as_(who or site.reader).get(f"/documents/{doc_id}").json()  # type: ignore[arg-type]


def first_doc(site: Site) -> str:
    return site.as_(site.reader).get(f"/collections/{site.collection}/documents").json()[0]["id"]


def test_the_list_says_who_changed_each_document_and_when(ready: Site) -> None:
    ready.world.clock.advance(days=1)
    (row,) = ready.as_(ready.reader).get(f"/collections/{ready.collection}/documents").json()
    assert row["name"] == "guide.pdf" and row["status"] == "ready" and row["pages"] > 1 and row["chunks"] > 0
    assert row["updated_by"] == "Test Person" and row["updated_at"] and row["size_bytes"] > 0
    assert row["mime_type"] == "application/pdf"


def test_the_detail_has_passages_in_reading_order_grouped_by_page(ready: Site) -> None:
    d = detail(ready, first_doc(ready))
    passages = d["passages"]
    assert len(passages) > 3 and d["pages"] > 1 and d["can_edit"] is False
    assert [p["ordinal"] for p in passages] == sorted(p["ordinal"] for p in passages)
    pages = [p["page"] for p in passages]
    assert pages == sorted(pages) and pages[0] == 1
    assert all(p["text"] and p["token_count"] > 0 for p in passages)
    assert detail(ready, first_doc(ready), ready.editor)["can_edit"] is True


def test_repeated_text_between_neighbouring_passages_is_marked_as_muted(ready: Site) -> None:
    ready.world.set_retrieval(chunk_size=128, chunk_overlap=48)
    doc_id = ready.one(
        "long.txt", (" ".join(f"Sentence number {i} says something about topic {i * 3}." for i in range(80))).encode()
    )
    ready.world.work()
    passages = detail(ready, str(doc_id))["passages"]
    assert len(passages) > 2 and passages[0]["muted"] == []
    muted = [p for p in passages[1:] if p["muted"]]
    assert muted
    for p, prev in zip(passages[1:], passages, strict=False):
        for start, end in p["muted"]:
            assert prev["text"].endswith(p["text"][start:end])


def test_the_versions_say_who_uploaded_them(ready: Site) -> None:
    doc_id = first_doc(ready)
    ready.world.clock.advance(minutes=3)
    ready.as_(ready.editor).put(f"/documents/{doc_id}", files=[attach("g.txt", files.text_bytes(), "file")])
    ready.world.work()
    versions = detail(ready, doc_id)["versions"]
    assert len(versions) == 2 and all(v["uploaded_by_name"] == "Test Person" for v in versions)
    assert versions[0]["replaced_at"] is None and versions[1]["replaced_at"] is not None  # newest first


def test_a_document_that_is_not_ready_has_no_passages_yet(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    d = detail(site, str(doc_id))
    assert d["status"] == "queued" and d["passages"] == [] and d["pages"] is None


def test_restoring_an_earlier_version_makes_it_current_again(ready: Site) -> None:
    doc_id = first_doc(ready)
    editor = ready.as_(ready.editor)
    editor.put(f"/documents/{doc_id}", files=[attach("g.md", files.markdown_bytes(), "file")])
    ready.world.work()
    v2, v1 = detail(ready, doc_id)["versions"]
    assert v1["mime_type"] == "application/pdf" and v2["mime_type"] == "text/markdown"
    r = editor.post(f"/documents/{doc_id}/versions/{v1['id']}/restore")
    assert r.status_code == 200 and r.json()["status"] == "queued"
    ready.world.work()
    after = detail(ready, doc_id)
    assert len(after["versions"]) == 3 and after["versions"][0]["mime_type"] == "application/pdf"
    assert after["versions"][0]["id"] == after["current_version_id"] and after["pages"] > 1
    assert "document_version_restored" in ready.world.audit_actions()


def test_restore_is_refused_when_it_makes_no_sense(ready: Site) -> None:
    doc_id = first_doc(ready)
    editor = ready.as_(ready.editor)
    current = detail(ready, doc_id)["current_version_id"]
    assert editor.post(f"/documents/{doc_id}/versions/{current}/restore").status_code == 409
    assert editor.post(f"/documents/{doc_id}/versions/{uuid.uuid4()}/restore").status_code == 404
    editor.put(f"/documents/{doc_id}", files=[attach("g.md", files.markdown_bytes(), "file")])  # now queued
    old = detail(ready, doc_id)["versions"][-1]["id"]
    assert editor.post(f"/documents/{doc_id}/versions/{old}/restore").status_code == 409


def test_restore_when_the_stored_file_is_gone(ready: Site) -> None:
    doc_id = first_doc(ready)
    editor = ready.as_(ready.editor)
    editor.put(f"/documents/{doc_id}", files=[attach("g.md", files.markdown_bytes(), "file")])
    ready.world.work()
    old = detail(ready, doc_id)["versions"][-1]
    with ready.world.db() as db:
        from db.models import DocumentVersion

        ready.world.store.delete(db.get(DocumentVersion, uuid.UUID(old["id"])).file_key)  # type: ignore[union-attr]
    assert editor.post(f"/documents/{doc_id}/versions/{old['id']}/restore").status_code == 410


def test_who_may_restore_a_version(ready: Site) -> None:
    doc_id = first_doc(ready)
    ready.as_(ready.editor).put(f"/documents/{doc_id}", files=[attach("g.md", files.markdown_bytes(), "file")])
    ready.world.work()
    old = detail(ready, doc_id)["versions"][-1]["id"]
    url = f"/documents/{doc_id}/versions/{old}/restore"
    assert ready.as_(ready.reader).post(url).status_code == 403
    assert ready.as_(ready.outsider).post(url).status_code == 404
    assert ready.world.browser().post(url).status_code == 401
