"""The FileStore contract, run against the local folder, an in-memory stand-in for Azure, and (when one is
running) the real Azurite emulator through the real Azure SDK."""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

from core.files import FileNotInStore, FileStore, LocalFileStore
from core.files_azure import AzureBlobFileStore


class _Blob:
    def __init__(self, data: bytes):
        self._data = data

    def readall(self) -> bytes:
        return self._data


class _FakeContainer:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.created = False

    def create_container(self) -> None:
        if self.created:
            raise ResourceExistsError("exists")
        self.created = True

    def upload_blob(self, key: str, data: bytes, overwrite: bool = False) -> None:
        if key in self.blobs and not overwrite:
            raise ResourceExistsError("exists")
        self.blobs[key] = data

    def download_blob(self, key: str) -> _Blob:
        if key not in self.blobs:
            raise ResourceNotFoundError("missing")
        return _Blob(self.blobs[key])

    def delete_blob(self, key: str) -> None:
        if key not in self.blobs:
            raise ResourceNotFoundError("missing")
        del self.blobs[key]

    def get_blob_client(self, key: str) -> Any:
        container = self

        class Client:
            def exists(self) -> bool:
                return key in container.blobs

        return Client()


class _FakeService:
    def __init__(self) -> None:
        self.container = _FakeContainer()

    def get_container_client(self, name: str) -> _FakeContainer:
        return self.container


# The emulator's account and key are published by Microsoft and identical for everyone; they protect nothing.
_EMULATOR_ACCOUNT = "devstoreaccount1"
_EMULATOR_KEY = (
    "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="  # gitleaks:allow
)


def _azurite() -> AzureBlobFileStore | None:
    endpoint = os.environ.get("AZURITE_BLOB_ENDPOINT")  # e.g. http://127.0.0.1:10000/devstoreaccount1
    if not endpoint:
        return None
    conn = (
        f"DefaultEndpointsProtocol=http;AccountName={_EMULATOR_ACCOUNT};"
        f"AccountKey={_EMULATOR_KEY};BlobEndpoint={endpoint};"
    )
    store = AzureBlobFileStore(f"test-{uuid.uuid4().hex[:8]}", connection_string=conn)
    store.ensure_container()
    return store


@pytest.fixture(params=["local", "azure-fake", "azurite"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[FileStore]:
    if request.param == "local":
        yield LocalFileStore(tmp_path)
    elif request.param == "azure-fake":
        yield AzureBlobFileStore("c", service=_FakeService())
    else:
        real = _azurite()
        if real is None:
            pytest.skip("AZURITE_BLOB_ENDPOINT is not set")
        yield real


def test_put_get_exists_delete(store: FileStore) -> None:
    key = f"documents/{uuid.uuid4().hex}/original.pdf"
    assert not store.exists(key)
    store.put(key, b"%PDF first")
    assert store.exists(key) and store.get(key) == b"%PDF first"
    store.put(key, b"%PDF second")  # overwriting is allowed: the app writes each version under its own key anyway
    assert store.get(key) == b"%PDF second"
    store.delete(key)
    assert not store.exists(key)


def test_a_missing_file_is_a_clear_error_and_deleting_it_is_not(store: FileStore) -> None:
    with pytest.raises(FileNotInStore):
        store.get("documents/nothing-here")
    store.delete("documents/nothing-here")


@pytest.mark.parametrize("key", ["../secret", "a/../../b", "/abs", "a//b", "a b", "", ".hidden", "a/..", "x\\y"])
def test_keys_that_could_name_something_else_are_refused(store: FileStore, key: str) -> None:
    for call in (lambda: store.put(key, b"x"), lambda: store.get(key), lambda: store.exists(key)):
        with pytest.raises(ValueError, match="invalid file key"):
            call()


def test_the_container_is_created_once_and_a_second_attempt_is_harmless() -> None:
    azure = AzureBlobFileStore("c", service=_FakeService())
    azure.ensure_container()
    azure.ensure_container()


def test_azure_needs_an_account_or_a_connection_string() -> None:
    with pytest.raises(RuntimeError, match="AZURE_STORAGE_ACCOUNT_URL"):
        AzureBlobFileStore("c")
