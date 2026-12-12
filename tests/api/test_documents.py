"""Upload, replace, re-index, remove and the jobs list, as each role."""

import uuid
from typing import Any

from tests import files
from tests.api.conftest import World
from tests.api.site import Site, attach

# ---------------------------------------------------------------- uploading


def test_an_editor_uploads_a_file_and_it_is_queued(site: Site) -> None:
    content = files.docx_bytes()  # built once: a new Word file carries a timestamp, so two builds can differ
    r = site.upload(site.editor, ("policy.docx", content))
    assert r.status_code == 200
    (result,) = r.json()
    assert result["status"] == "queued" and result["name"] == "policy.docx"
    doc = site.document(uuid.UUID(result["document_id"]))
    assert doc.status == "queued" and doc.created_by == site.editor.id
    (version,) = site.versions(doc.id)
    assert version.mime_type.endswith("wordprocessingml.document") and len(version.sha256) == 64
    assert site.world.store.get(version.file_key) == content
    jobs = site.as_(site.editor).get(f"/jobs?collection_id={site.collection}").json()
    assert [(j["document_name"], j["state"]) for j in jobs] == [("policy.docx", "queued")]


def test_the_file_is_stored_under_a_generated_key_not_its_name(site: Site) -> None:
    doc_id = uuid.UUID(site.upload(site.editor, ("../../evil name.txt", files.text_bytes())).json()[0]["document_id"])
    (version,) = site.versions(doc_id)
    assert version.file_key == f"documents/{doc_id}/{version.id}"
    assert site.document(doc_id).name == "evil name.txt"


def test_every_supported_type_is_accepted_in_one_request(site: Site) -> None:
    r = site.upload(site.editor, *[(n, make()) for n, make in files.ALL_TYPES.items()])
    assert [x["status"] for x in r.json()] == ["queued"] * 7


def test_the_type_is_decided_by_content_not_name(site: Site) -> None:
    r = site.upload(
        site.editor,
        ("looks-like.pdf", b"MZ\x90\x00" + bytes(range(256)) * 8),
        ("really-a-docx.pdf", files.docx_bytes()),
    )
    first, second = r.json()
    assert first["status"] == "rejected" and "isn't supported" in first["reason"]
    assert second["status"] == "queued"
    (version,) = site.versions(uuid.UUID(second["document_id"]))
    assert version.mime_type.endswith("wordprocessingml.document")


def test_a_bad_file_does_not_stop_the_others(site: Site) -> None:
    r = site.upload(site.editor, ("empty.txt", b""), ("good.md", files.markdown_bytes()))
    assert [x["status"] for x in r.json()] == ["rejected", "queued"]
    assert r.json()[0]["reason"] == "This file is empty."


def test_files_over_the_size_limit_are_rejected(make_world: Any) -> None:
    world: World = make_world(max_upload_mb=1)
    s = Site(world)
    r = s.upload(s.editor, ("big.txt", b"a" * (1024 * 1024 + 1)), ("ok.txt", files.text_bytes()))
    assert [x["status"] for x in r.json()] == ["rejected", "queued"]
    assert "larger than 1 MB" in r.json()[0]["reason"]


def test_too_many_files_in_one_request_are_refused(make_world: Any) -> None:
    world: World = make_world(max_files_per_upload=2)
    s = Site(world)
    r = s.upload(s.editor, *[(f"f{i}.txt", files.text_bytes() + bytes([65 + i])) for i in range(3)])
    assert r.status_code == 422 and "up to 2 files" in r.json()["detail"]
    assert s.as_(s.editor).get(f"/collections/{s.collection}/documents").json() == []


def test_the_same_file_twice_is_skipped(site: Site) -> None:
    first = site.upload(site.editor, ("a.txt", files.text_bytes())).json()[0]
    again = site.upload(site.editor, ("renamed.txt", files.text_bytes())).json()[0]
    assert again["status"] == "skipped" and again["document_id"] == first["document_id"]
    assert "already in the collection as “a.txt”" in again["reason"]


def test_the_same_content_is_not_skipped_in_another_collection(site: Site) -> None:
    site.world.grant(site.other, user=site.editor, level="edit")
    site.upload(site.editor, ("a.txt", files.text_bytes()))
    r = site.upload(site.editor, ("a.txt", files.text_bytes()), collection=site.other)
    assert r.json()[0]["status"] == "queued"


def test_a_different_file_with_a_used_name_is_pointed_to_replace(site: Site) -> None:
    site.upload(site.editor, ("notes.txt", files.text_bytes()))
    r = site.upload(site.editor, ("notes.txt", b"A completely different set of notes with enough words in it."))
    assert r.json()[0]["status"] == "rejected" and "Replace" in r.json()[0]["reason"]


def test_uploads_are_written_to_the_audit_log(site: Site) -> None:
    site.one()
    assert "document_uploaded" in site.world.audit_actions()


# -------------------------------------------------------------- who may do it


def test_a_reader_cannot_upload(site: Site) -> None:
    r = site.upload(site.reader, ("a.txt", files.text_bytes()))
    assert r.status_code == 403


def test_an_editor_cannot_upload_to_a_collection_they_do_not_edit(site: Site) -> None:
    r = site.upload(site.editor, ("a.txt", files.text_bytes()), collection=site.other)
    assert r.status_code == 404
    assert site.upload(site.outsider, ("a.txt", files.text_bytes())).status_code == 404


def test_an_admin_can_upload_anywhere(site: Site) -> None:
    for collection in (site.collection, site.other):
        r = site.upload(site.admin, ("a.txt", files.text_bytes()), collection=collection)
        assert r.json()[0]["status"] == "queued"


def test_uploading_needs_a_signed_in_user_and_the_csrf_token(site: Site, world: World) -> None:
    anonymous = world.browser()
    r = anonymous.post(f"/collections/{site.collection}/documents", files=[attach("a.txt", b"hello there")])
    assert r.status_code == 401
    actor = site.as_(site.editor)
    actor.csrf = None
    r = actor.post(f"/collections/{site.collection}/documents", files=[attach("a.txt", files.text_bytes())])
    assert r.status_code == 403


# ------------------------------------------------------------------ replace


def test_replacing_adds_a_version_and_queues_it(site: Site) -> None:
    doc_id = site.one("handbook.md", files.markdown_bytes())
    site.world.work()
    r = site.as_(site.editor).put(f"/documents/{doc_id}", files=[attach("whatever.txt", files.text_bytes(), "file")])
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert len(site.versions(doc_id)) == 2
    assert site.document(doc_id).name == "handbook.md"  # the document keeps its name
    assert "document_replaced" in site.world.audit_actions()


def test_replacing_with_the_same_file_changes_nothing(site: Site) -> None:
    doc_id = site.one("handbook.md", files.markdown_bytes())
    site.world.work()
    r = site.as_(site.editor).put(f"/documents/{doc_id}", files=[attach("x.md", files.markdown_bytes(), "file")])
    assert r.json()["status"] == "skipped" and len(site.versions(doc_id)) == 1


def test_replacing_with_an_unsupported_file_is_refused(site: Site) -> None:
    doc_id = site.one()
    site.world.work()
    r = site.as_(site.editor).put(f"/documents/{doc_id}", files=[attach("x.bin", bytes(range(256)) * 4, "file")])
    assert r.status_code == 422 and "isn't supported" in r.json()["detail"]


def test_a_document_that_is_still_processing_cannot_be_replaced_or_reindexed(site: Site) -> None:
    doc_id = site.one()  # not processed yet: queued
    editor = site.as_(site.editor)
    assert editor.put(f"/documents/{doc_id}", files=[attach("x.txt", files.text_bytes(), "file")]).status_code == 409
    assert editor.post(f"/documents/{doc_id}/reindex").status_code == 409


# ------------------------------------------------------------------- remove


def test_removing_hides_the_document_everywhere(site: Site) -> None:
    doc_id = site.one()
    editor = site.as_(site.editor)
    assert editor.delete(f"/documents/{doc_id}").status_code == 204
    assert editor.get(f"/documents/{doc_id}").status_code == 404
    assert editor.get(f"/collections/{site.collection}/documents").json() == []
    assert editor.get(f"/jobs?collection_id={site.collection}").json() == []
    assert site.as_(site.reader).get(f"/documents/{doc_id}").status_code == 404
    assert site.as_(site.admin).get(f"/documents/{doc_id}").status_code == 404
    assert "document_removed" in site.world.audit_actions()
    # the version and its file are kept for the retention period
    assert len(site.versions(doc_id)) == 1


def test_a_removed_file_can_be_uploaded_again(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    site.as_(site.editor).delete(f"/documents/{doc_id}")
    r = site.upload(site.editor, ("a.txt", files.text_bytes()))
    assert r.json()[0]["status"] == "queued" and r.json()[0]["document_id"] != str(doc_id)


# --------------------------------------------------------------------- jobs


def test_jobs_need_the_editor_role_and_edit_access(site: Site) -> None:
    site.one()
    url = f"/jobs?collection_id={site.collection}"
    assert site.as_(site.reader).get(url).status_code == 403
    assert site.as_(site.outsider).get(url).status_code == 404
    assert site.as_(site.admin).get(url).status_code == 200
    assert site.as_(site.editor).get("/jobs").status_code == 422


def test_jobs_show_only_the_latest_job_of_each_document(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    site.world.work()
    site.as_(site.editor).post(f"/documents/{doc_id}/reindex")
    jobs = site.as_(site.editor).get(f"/jobs?collection_id={site.collection}").json()
    assert len(jobs) == 1 and jobs[0]["state"] == "queued"
    site.world.work()
    jobs = site.as_(site.editor).get(f"/jobs?collection_id={site.collection}").json()
    assert jobs[0]["state"] == "done" and jobs[0]["progress"] == 100 and jobs[0]["stage"] == "ready"
