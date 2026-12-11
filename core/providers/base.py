from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence

from core.search.base import Vector


class ModelProvider(ABC):
    """Embeddings and streamed chat from one vendor."""

    name: str
    # Filled in by a per-request FailoverProvider: who actually answered.
    model_used: str | None = None
    provider_used: str | None = None
    fallback_used: bool = False

    @abstractmethod
    def embed(self, texts: Sequence[str], *, model: str, dim: int) -> Vector:
        """One L2-normalised row of length `dim` per text."""

    @abstractmethod
    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        """Yield the answer text as it is written."""
