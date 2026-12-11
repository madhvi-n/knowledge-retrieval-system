"""A small organisation for ingestion tests: one collection to edit, one to stay out of."""

import io
import uuid
from typing import Any

from db.models import Document, DocumentVersion
from tests import files
from tests.api.conftest import Actor, Person, World


def attach(name: str, data: bytes, field: str = "files") -> tuple[str, tuple[str, io.BytesIO, str]]:
    return field, (name, io.BytesIO(data), "application/octet-stream")


class Site:
    def __init__(self, world: World):
        self.world = world
        self.collection = world.add_collection("Handbook")
        self.other = world.add_collection("Finance")
        self.admin = world.add_user("admin")
        self.editor = world.add_user("editor")
        self.reader = world.add_user("reader")
        self.outsider = world.add_user("editor")  # an editor, but of another collection
        world.grant(self.collection, user=self.editor, level="edit")
        world.grant(self.collection, user=self.reader, level="read")
        world.grant(self.other, user=self.outsider, level="edit")

    def as_(self, who: Person) -> Actor:
        return self.world.login(who)

    def upload(self, who: Person, *named: tuple[str, bytes], collection: uuid.UUID | None = None) -> Any:
        return self.as_(who).post(
            f"/collections/{collection or self.collection}/documents", files=[attach(n, d) for n, d in named]
        )

    def one(self, name: str = "policy.docx", data: bytes | None = None) -> uuid.UUID:
        r = self.upload(self.editor, (name, data or files.docx_bytes()))
        assert r.status_code == 200 and r.json()[0]["status"] == "queued", r.text
        return uuid.UUID(r.json()[0]["document_id"])

    def versions(self, document_id: uuid.UUID) -> list[DocumentVersion]:
        with self.world.db() as db:
            return list(
                db.query(DocumentVersion).filter_by(document_id=document_id).order_by(DocumentVersion.uploaded_at)
            )

    def document(self, document_id: uuid.UUID) -> Document:
        with self.world.db() as db:
            doc = db.get(Document, document_id)
            assert doc is not None
            return doc
