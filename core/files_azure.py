"""Azure Blob Storage for uploaded files. Locally the same code talks to the Azurite emulator.

Keys are checked the same way as the local store, so a key can never name anything but one blob.
Production signs in with a managed identity (no key in the environment); Azurite uses a connection string.
"""

from typing import Any

from core.files import _KEY, FileNotInStore, FileStore


def _check(key: str) -> str:
    if not _KEY.match(key) or ".." in key.split("/"):
        raise ValueError("invalid file key")
    return key


class AzureBlobFileStore(FileStore):
    def __init__(
        self,
        container: str,
        *,
        account_url: str = "",
        connection_string: str = "",
        credential: Any = None,
        service: Any = None,
    ):
        if service is None:
            from azure.storage.blob import BlobServiceClient

            if connection_string:
                service = BlobServiceClient.from_connection_string(connection_string)
            elif account_url:
                if credential is None:
                    from azure.identity import DefaultAzureCredential

                    credential = DefaultAzureCredential()
                service = BlobServiceClient(account_url, credential=credential)
            else:
                raise RuntimeError("Set AZURE_STORAGE_ACCOUNT_URL (or AZURE_STORAGE_CONNECTION_STRING for Azurite)")
        self._container = service.get_container_client(container)

    def ensure_container(self) -> None:
        """Create the container when it is missing. Azurite starts empty; in Azure the infrastructure makes it."""
        from azure.core.exceptions import ResourceExistsError

        try:
            self._container.create_container()
        except ResourceExistsError:
            pass

    def put(self, key: str, data: bytes) -> None:
        self._container.upload_blob(_check(key), data, overwrite=True)

    def get(self, key: str) -> bytes:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return bytes(self._container.download_blob(_check(key)).readall())
        except ResourceNotFoundError:
            raise FileNotInStore(key) from None

    def delete(self, key: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self._container.delete_blob(_check(key))
        except ResourceNotFoundError:
            pass

    def exists(self, key: str) -> bool:
        return bool(self._container.get_blob_client(_check(key)).exists())
