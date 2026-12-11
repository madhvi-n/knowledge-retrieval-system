from collections.abc import Sequence

from core.providers.fake import FakeProvider
from core.search.base import Chunk
from core.search.local import LocalBackend
from core.settings import RetrievalSettings

DIM = 256
PROVIDER = FakeProvider()
SETTINGS = RetrievalSettings(embedding_dim=DIM)
FIXTURE_PDF = "tests/fixtures/AI_QnA_Guide_Extended.pdf"

# (chunk id, collection, document, text). Two collections talk about different things.
CORPUS: list[tuple[str, str, str, str]] = [
    ("hr-1", "hr", "leave.pdf", "Employees receive twenty five days of annual leave each year."),
    ("hr-2", "hr", "leave.pdf", "Parental leave policy allows sixteen weeks of paid absence."),
    ("hr-3", "hr", "conduct.pdf", "The zyxwv escalation form must be filed with the people team."),
    ("eng-1", "eng", "deploy.md", "Production deployments run through the release pipeline every Tuesday."),
    ("eng-2", "eng", "deploy.md", "Rollback restores the previous container revision within minutes."),
    ("fin-1", "fin", "budget.xlsx", "The annual budget for cloud spend is reviewed every quarter."),
]


def make_chunk(cid: str, collection: str, document: str, text: str, page: int | None = 1) -> Chunk:
    return Chunk(cid, collection, document, document, page, "", 0, text, len(text.split()))


def build_local(rows: Sequence[tuple[str, str, str, str]] = CORPUS) -> LocalBackend:
    backend = LocalBackend(DIM)
    chunks = [make_chunk(*r) for r in rows]
    backend.add(chunks, PROVIDER.embed([c.text for c in chunks], model="m", dim=DIM))
    return backend


def embed(text: str):  # type: ignore[no-untyped-def]
    return PROVIDER.embed([text], model="m", dim=DIM)[0]
