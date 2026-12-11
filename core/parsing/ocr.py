"""Text recognition for scanned PDF pages, through Azure Document Intelligence's "read" model."""

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence

import httpx

API_VERSION = "2024-11-30"


class OcrError(Exception):
    """The recognition service failed. Worth trying again later."""


class OcrEngine(ABC):
    @abstractmethod
    def read_pages(self, pdf: bytes, pages: Sequence[int]) -> dict[int, str]:
        """Text for the given 1-based page numbers of a PDF."""


class DocumentIntelligenceOcr(OcrEngine):
    def __init__(
        self,
        endpoint: str,
        key: str,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        poll_seconds: float = 2.0,
        max_polls: int = 150,
    ):
        self._endpoint = endpoint.rstrip("/")
        self._headers = {"Ocp-Apim-Subscription-Key": key}
        self._client = client or httpx.Client(timeout=60)
        self._sleep, self._poll_seconds, self._max_polls = sleep, poll_seconds, max_polls

    def read_pages(self, pdf: bytes, pages: Sequence[int]) -> dict[int, str]:
        url = f"{self._endpoint}/documentintelligence/documentModels/prebuilt-read:analyze"
        try:
            started = self._client.post(
                url,
                params={"api-version": API_VERSION, "pages": ",".join(str(p) for p in pages)},
                headers={**self._headers, "Content-Type": "application/pdf"},
                content=pdf,
            )
            started.raise_for_status()
            poll_url = started.headers["operation-location"]
            for _ in range(self._max_polls):
                state = self._client.get(poll_url, headers=self._headers)
                state.raise_for_status()
                body = state.json()
                if body.get("status") == "succeeded":
                    result = body["analyzeResult"]["pages"]
                    return {
                        int(p["pageNumber"]): "\n".join(line["content"] for line in p.get("lines", [])) for p in result
                    }
                if body.get("status") == "failed":
                    raise OcrError("text recognition failed")
                self._sleep(self._poll_seconds)
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise OcrError(f"text recognition service error: {type(e).__name__}") from None
        raise OcrError("text recognition did not finish in time")
