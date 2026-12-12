from sqlalchemy import select

from api.reindex import main, reindex_all
from db.models import AuditLog, Document, DocumentVersion
from tests import files
from tests.api.asking import ask
from tests.api.site import Site


def test_every_idle_document_gets_a_new_version_and_keeps_answering_meanwhile(site: Site) -> None:
    first = site.one("policy.docx", files.docx_bytes())
    second = site.one("notes.txt", files.text_bytes())
    site.world.work()
    with site.world.db() as db:
        before = {d: db.get(Document, d).current_version_id for d in (first, second)}
        db.get(Document, second).status = "processing"  # being worked on right now: left alone
        db.commit()
        count = reindex_all(site.world.app, db, site.admin.id)
        assert count == 1
        versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == first)).all()
        assert len(versions) == 2
        assert db.get(Document, first).current_version_id == before[first]  # the old one still answers
        assert [a.action for a in db.scalars(select(AuditLog)) if a.action == "reindex_all"] == ["reindex_all"]
    ask(site.as_(site.reader), "How many days of annual leave do employees receive?")  # not interrupted
    site.world.work()
    with site.world.db() as db:
        assert db.get(Document, first).current_version_id != before[first]  # the new version took over
        assert db.get(Document, first).status == "ready"


def test_deleted_documents_are_not_brought_back(site: Site) -> None:
    doc = site.one("policy.docx", files.docx_bytes())
    site.world.work()
    site.as_(site.editor).delete(f"/documents/{doc}")
    with site.world.db() as db:
        assert reindex_all(site.world.app, db, site.admin.id) == 0


def test_the_command_reports_when_there_is_no_admin(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    class _App:
        class state:  # noqa: N801
            sessionmaker = staticmethod(lambda: _Db())

    class _Db:
        def __enter__(self) -> "_Db":
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def scalars(self, q: object) -> "_Db":
            return self

        def first(self) -> None:
            return None

    monkeypatch.setattr("api.main.create_app", lambda: _App())
    assert main([]) == 1
    assert "No matching admin" in capsys.readouterr().err
