"""The settings choose the file store, queue and index; Azure pieces are checked against stand-ins."""

from typing import Any

import pytest

from api import backends
from api.backends import AzureIndex, build_file_store, build_index, build_queue, build_worker_backend, index_token
from api.config import Settings
from api.index import LocalFileIndex
from core.files import LocalFileStore
from core.search.azure_search import AzureSearchBackend
from core.search.local import LocalBackend
from db.queue import PostgresJobQueue
from tests import files
from tests.api.conftest import World
from tests.api.site import Site
from tests.fake_azure_search import FakeAzureSearch


def settings(**kw: Any) -> Settings:
    return Settings(app_env="test", secret_key="x" * 40, totp_encryption_key="k", **kw)


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"search_backend": "pinecone"}, "SEARCH_BACKEND must be"),
        ({"search_backend": "azure_search"}, "AZURE_SEARCH_ENDPOINT is required"),
        ({"file_store": "s3"}, "FILE_STORE must be"),
        ({"file_store": "azure_blob"}, "AZURE_STORAGE_ACCOUNT_URL is required"),
        ({"job_queue": "kafka"}, "JOB_QUEUE must be"),
        ({"job_queue": "servicebus"}, "SERVICEBUS_NAMESPACE is required"),
    ],
)
def test_startup_refuses_half_configured_azure_choices(kw: dict[str, str], message: str) -> None:
    with pytest.raises(RuntimeError, match=message):
        settings(**kw).check_startup()


def test_a_complete_azure_configuration_starts() -> None:
    settings(
        search_backend="azure_search",
        azure_search_endpoint="https://s.search.windows.net",
        file_store="azure_blob",
        azure_storage_account_url="https://a.blob.core.windows.net",
        job_queue="servicebus",
        servicebus_namespace="n.servicebus.windows.net",
    ).check_startup()


def test_local_choices_are_the_default(world: World, tmp_path: Any) -> None:
    s = settings(file_store_dir=str(tmp_path / "f"), index_dir=str(tmp_path / "i"))
    sessions = world.app.state.sessionmaker
    assert isinstance(build_file_store(s), LocalFileStore)
    assert type(build_queue(s, sessions, world.clock)) is PostgresJobQueue
    assert isinstance(build_index(s, lambda: 256, sessions), LocalFileIndex)
    backend, make, save = build_worker_backend(s, 256)
    assert isinstance(backend, LocalBackend) and make(128).dim == 128
    save(backend)
    assert (tmp_path / "i" / "chunks.json").exists()


def test_the_index_token_changes_when_documents_arrive_or_go(site: Site) -> None:
    sessions = site.world.app.state.sessionmaker
    empty = index_token(sessions)
    assert index_token(sessions) == empty  # stable while nothing changes
    doc = site.one("a.txt", files.text_bytes())
    site.world.work()
    added = index_token(sessions)
    assert added != empty
    site.as_(site.editor).delete(f"/documents/{doc}")
    assert index_token(sessions) != added


@pytest.fixture
def azure_index(world: World, monkeypatch: pytest.MonkeyPatch) -> tuple[AzureIndex, dict[int, FakeAzureSearch]]:
    fakes: dict[int, FakeAzureSearch] = {}

    def fake_backend(s: Settings, dim: int, version: Any = None) -> AzureSearchBackend:
        fakes[dim] = FakeAzureSearch()
        return AzureSearchBackend(
            "https://x.search.windows.net", "t", dim, api_key="test-key", client=fakes[dim].client(), version=version
        )

    monkeypatch.setattr(backends, "azure_backend", fake_backend)
    dim = {"v": 256}
    index = AzureIndex(
        settings(search_backend="azure_search", azure_search_endpoint="https://x"),
        lambda: dim["v"],
        world.app.state.sessionmaker,
    )
    index.dim = dim  # type: ignore[attr-defined]
    return index, fakes


def test_the_azure_view_creates_the_index_once_and_never_blocks_searches(
    azure_index: tuple[AzureIndex, dict[int, FakeAzureSearch]],
) -> None:
    index, fakes = azure_index
    backend, token = index.current()
    again, token2 = index.current()
    assert backend is again and token == token2
    assert [m for m, _, _ in fakes[256].requests].count("PUT") == 1  # ensure_index ran once
    with index.lock, index.lock:  # a second holder would deadlock on a real lock
        pass


def test_a_new_embedding_size_means_a_new_empty_index(
    azure_index: tuple[AzureIndex, dict[int, FakeAzureSearch]],
) -> None:
    index, fakes = azure_index
    first, _ = index.current()
    index.dim["v"] = 384  # type: ignore[attr-defined]
    second, _ = index.current()
    assert first is not second and second.index_name.endswith("-384") and first.index_name.endswith("-256")
    assert set(fakes) == {256, 384}


def test_the_worker_makes_an_empty_azure_index_when_the_vector_size_changes(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[int] = []

    def fake_backend(s: Settings, dim: int, version: Any = None) -> AzureSearchBackend:
        made.append(dim)
        return AzureSearchBackend(
            "https://x.search.windows.net", "t", dim, api_key="test-key", client=FakeAzureSearch().client()
        )

    monkeypatch.setattr(backends, "azure_backend", fake_backend)
    s = settings(search_backend="azure_search", azure_search_endpoint="https://x")
    backend, make, save = build_worker_backend(s, 256)
    ingestor = world.ingestor()
    ingestor.backend, ingestor.new_backend, ingestor.persist = backend, make, lambda: save(ingestor.backend)
    world.set_retrieval(embedding_dim=384)
    ingestor.retrieval = world.retrieval
    ingestor._match_index_to_settings()
    assert made == [256, 384] and ingestor.backend.dim == 384  # type: ignore[attr-defined]
