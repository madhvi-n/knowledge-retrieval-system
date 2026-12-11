"""Permission-leak suite for ingestion: no route reveals, changes or counts a document the user cannot reach."""

import uuid
from collections.abc import Callable
from typing import Any

from tests import files
from tests.api.conftest import Actor
from tests.api.site import Site, attach
from tests.api.test_ingestion_worker import search

MISSING = uuid.UUID("00000000-0000-4000-8000-00000000dead")
SECRET = "The zyxwv acquisition codename is Falcon and must stay inside the finance team only."


def secret_document(site: Site) -> uuid.UUID:
    """A processed document in the collection `site.other`, which `site.editor` and `site.reader` cannot reach."""
    r = site.upload(site.admin, ("secret.txt", SECRET.encode()), collection=site.other)
    site.world.work()
    return uuid.UUID(r.json()[0]["document_id"])


def requests_for(doc_id: uuid.UUID, collection: uuid.UUID) -> dict[str, Callable[[Actor], Any]]:
    return {
        "read": lambda a: a.get(f"/documents/{doc_id}"),
        "replace": lambda a: a.put(f"/documents/{doc_id}", files=[attach("x.txt", b"new content here", "file")]),
        "reindex": lambda a: a.post(f"/documents/{doc_id}/reindex"),
        "remove": lambda a: a.delete(f"/documents/{doc_id}"),
        "list": lambda a: a.get(f"/collections/{collection}/documents"),
        "upload": lambda a: a.post(f"/collections/{collection}/documents", files=[attach("x.txt", b"some text here")]),
        "jobs": lambda a: a.get(f"/jobs?collection_id={collection}"),
    }


def test_a_hidden_document_looks_exactly_like_one_that_does_not_exist(site: Site) -> None:
    doc_id = secret_document(site)
    nobody = site.world.add_user("editor")
    for who in (site.editor, site.reader, nobody):  # none of them can reach the finance collection
        actor = site.as_(who)
        real, missing = requests_for(doc_id, site.other), requests_for(MISSING, MISSING)
        for name in real:
            got, expected = real[name](actor), missing[name](actor)
            if who is site.reader and name in {"replace", "reindex", "remove", "upload", "jobs"}:
                assert got.status_code == 403, f"{name}: readers lack the editor role"
                continue
            assert (got.status_code, got.json()) == (expected.status_code, expected.json()), f"{name} as {who.email}"
            assert got.status_code == 404 and SECRET[:20] not in got.text


def test_nothing_changed_after_all_those_attempts(site: Site) -> None:
    doc_id = secret_document(site)
    actor = site.as_(site.editor)
    for call in requests_for(doc_id, site.other).values():
        call(actor)
    admin = site.as_(site.admin)
    detail = admin.get(f"/documents/{doc_id}").json()
    assert detail["status"] == "ready" and len(detail["versions"]) == 1
    assert [d["name"] for d in admin.get(f"/collections/{site.other}/documents").json()] == ["secret.txt"]


def test_a_reader_with_an_edit_grant_and_an_editor_with_only_a_read_grant_cannot_change_documents(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    site.world.work()
    capped_reader = site.world.add_user("reader")
    read_only_editor = site.world.add_user("editor")
    site.world.grant(site.collection, user=capped_reader, level="edit")
    site.world.grant(site.collection, user=read_only_editor, level="read")
    assert site.as_(capped_reader).delete(f"/documents/{doc_id}").status_code == 403
    assert site.as_(read_only_editor).delete(f"/documents/{doc_id}").status_code == 404
    assert (
        site.as_(read_only_editor).put(f"/documents/{doc_id}", files=[attach("b.txt", b"x y z", "file")]).status_code
        == 404
    )
    assert site.as_(read_only_editor).get(f"/documents/{doc_id}").status_code == 200  # reading is allowed
    upload = site.as_(read_only_editor).post(
        f"/collections/{site.collection}/documents", files=[attach("c.txt", files.text_bytes())]
    )
    assert upload.status_code == 404
    assert site.as_(read_only_editor).get(f"/jobs?collection_id={site.collection}").status_code == 404
    assert site.as_(read_only_editor).get(f"/collections/{site.collection}/documents").status_code == 200


def test_a_team_grant_gives_the_same_access_as_a_direct_one(site: Site) -> None:
    member = site.world.add_user("editor")
    team = site.world.add_team("Finance editors", member)
    upload = f"/collections/{site.other}/documents"
    assert site.as_(member).post(upload, files=[attach("x.txt", files.text_bytes())]).status_code == 404
    site.world.grant(site.other, team=team, level="edit")
    r = site.as_(member).post(upload, files=[attach("x.txt", files.text_bytes())])
    assert r.status_code == 200 and r.json()[0]["status"] == "queued"


def test_ingested_passages_are_tagged_so_the_collection_filter_hides_them(site: Site) -> None:
    secret_document(site)
    site.one("handbook.docx", files.docx_bytes())
    site.world.work()
    allowed_to_editor = (site.collection,)
    assert search(site.world, SECRET, *allowed_to_editor) != []  # other passages may match...
    assert all("Falcon" not in h.chunk.text for h in search(site.world, SECRET, *allowed_to_editor))
    assert any("Falcon" in h.chunk.text for h in search(site.world, SECRET, site.other))


def test_counts_and_progress_cover_only_readable_collections(site: Site) -> None:
    secret_document(site)
    site.one("a.txt", files.text_bytes())  # queued, not processed yet
    seen = site.as_(site.reader).get("/status").json()
    assert (seen["documents"], seen["running_jobs"]) == (0, 1)
    site.world.work()
    seen = site.as_(site.reader).get("/status").json()
    assert seen["documents"] == 1 and seen["state"] == "ready"
    assert site.as_(site.outsider).get("/status").json()["documents"] == 1  # only the finance document
    assert site.as_(site.admin).get("/status").json()["documents"] == 2


def test_removed_documents_are_not_counted(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    site.world.work()
    site.as_(site.editor).delete(f"/documents/{doc_id}")
    status = site.as_(site.editor).get("/status").json()
    assert (status["documents"], status["passages"], status["state"]) == (0, 0, "empty")
