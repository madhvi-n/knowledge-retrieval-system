import os
from collections.abc import Iterator, Sequence
from typing import Any

import numpy as np

from core.providers.base import ModelProvider
from core.search.base import Vector

EMBED_BATCH = 32


class GeminiProvider(ModelProvider):
    name = "gemini"

    def __init__(self, api_key: str | None = None, client: Any = None):
        if client is None:
            from google import genai

            key = api_key or os.environ.get("GEMINI_API_KEY")
            if not key:
                raise RuntimeError("GEMINI_API_KEY is not set")
            client = genai.Client(api_key=key)
        self._client = client

    def embed(self, texts: Sequence[str], *, model: str, dim: int) -> Vector:
        from google.genai import types

        config = types.EmbedContentConfig(output_dimensionality=dim)
        batches = []
        for start in range(0, len(texts), EMBED_BATCH):
            result = self._client.models.embed_content(
                model=model, contents=list(texts[start : start + EMBED_BATCH]), config=config
            )
            batches.append(np.array([e.values for e in result.embeddings], dtype=np.float32))
        vectors = np.vstack(batches) if batches else np.zeros((0, dim), dtype=np.float32)
        # Shortened embeddings are not unit length, so normalise every row ourselves.
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return (vectors / np.maximum(norms, 1e-9)).astype(np.float32)

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        from google.genai import types

        config = types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens)
        for chunk in self._client.models.generate_content_stream(model=model, contents=prompt, config=config):
            if chunk.text:
                yield chunk.text
