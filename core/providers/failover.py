"""Answer with a second provider when the first is slow to start or fails before writing anything.

Create one per request: it records which provider and model answered (`provider_used`,
`model_used`, `fallback_used`). Embeddings always come from the primary, because the index was
built with its vectors. Once the first token has been sent the primary is committed: a failure
after that is an error, not a fallback, so the user never gets two answers stitched together.
"""

import queue
import threading
from collections.abc import Iterator, Sequence

from core.providers.base import ModelProvider
from core.search.base import Vector


class FailoverProvider(ModelProvider):
    name = "failover"

    def __init__(
        self,
        primary: ModelProvider,
        secondary: ModelProvider,
        secondary_model: str,
        *,
        first_token_seconds: float = 10.0,
        stall_seconds: float = 60.0,
    ):
        self.primary, self.secondary, self.secondary_model = primary, secondary, secondary_model
        self.first_token_seconds, self.stall_seconds = first_token_seconds, stall_seconds

    def embed(self, texts: Sequence[str], *, model: str, dim: int) -> Vector:
        return self.primary.embed(texts, model=model, dim=dim)

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        self.model_used, self.provider_used, self.fallback_used = model, self.primary.name, False
        items: queue.Queue[tuple[str, object]] = queue.Queue()
        cancelled = threading.Event()

        def pump() -> None:
            try:
                for piece in self.primary.stream_chat(system=system, prompt=prompt, model=model, max_tokens=max_tokens):
                    if cancelled.is_set():
                        return
                    items.put(("text", piece))
                items.put(("end", None))
            except Exception as e:  # noqa: BLE001 - any failure of the primary is handed to the caller
                items.put(("error", e))

        threading.Thread(target=pump, daemon=True).start()
        try:
            kind, value = items.get(timeout=self.first_token_seconds)
        except queue.Empty:
            kind, value = "slow", None
        if kind == "text":
            yield str(value)
            while True:
                try:
                    kind, value = items.get(timeout=self.stall_seconds)
                except queue.Empty:
                    cancelled.set()
                    raise TimeoutError("the answer stalled") from None
                if kind == "text":
                    yield str(value)
                elif kind == "error":
                    assert isinstance(value, Exception)
                    raise value
                else:
                    return
        cancelled.set()  # slow, failed, or ended without a word
        self.fallback_used = True
        self.model_used, self.provider_used = self.secondary_model, self.secondary.name
        yield from self.secondary.stream_chat(
            system=system, prompt=prompt, model=self.secondary_model, max_tokens=max_tokens
        )
