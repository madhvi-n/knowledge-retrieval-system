"""Azure OpenAI over REST: streamed chat and embeddings. `model` is the deployment name."""

import json
import os
from collections.abc import Iterator, Sequence
from typing import Any

import httpx
import numpy as np

from rag.providers.base import ModelProvider
from rag.search.base import Vector

API_VERSION = "2024-10-21"
EMBED_BATCH = 64


class AzureOpenAIProvider(ModelProvider):
    name = "azure_openai"

    def __init__(
        self,
        endpoint: str | None = None,
        key: str | None = None,
        *,
        api_version: str = API_VERSION,
        reasoning_effort: str | None = None,
        client: httpx.Client | None = None,
    ):
        endpoint = endpoint or os.environ.get("AZURE_OPENAI_ENDPOINT", "")
        key = key or os.environ.get("AZURE_OPENAI_KEY", "")
        if not endpoint or not key:
            raise RuntimeError("AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_KEY must be set")
        self._base = endpoint.rstrip("/") + "/openai/deployments"
        self._params = {"api-version": api_version}
        self._headers = {"api-key": key}
        self._client = client or httpx.Client(timeout=httpx.Timeout(60, connect=10))
        # GPT-5-family deployments reason before answering, and those hidden tokens count against max_completion_tokens:
        # without a low effort a long answer can come back short or empty. Empty sends nothing (older, non-reasoning
        # deployments reject the field).
        if reasoning_effort is None:
            reasoning_effort = os.environ.get("AZURE_OPENAI_REASONING_EFFORT", "low")
        self._reasoning_effort = reasoning_effort

    def embed(self, texts: Sequence[str], *, model: str, dim: int) -> Vector:
        rows: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            r = self._client.post(
                f"{self._base}/{model}/embeddings",
                params=self._params,
                headers=self._headers,
                json={"input": list(texts[start : start + EMBED_BATCH]), "dimensions": dim},
            )
            r.raise_for_status()
            rows += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        vectors = np.array(rows, dtype=np.float32).reshape(len(rows), dim)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return (vectors / np.maximum(norms, 1e-9)).astype(np.float32)

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        body: dict[str, Any] = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "max_completion_tokens": max_tokens,
            "stream": True,
        }
        if self._reasoning_effort:
            body["reasoning_effort"] = self._reasoning_effort
        with self._client.stream(
            "POST", f"{self._base}/{model}/chat/completions", params=self._params, headers=self._headers, json=body
        ) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                for choice in json.loads(data).get("choices", []):
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        yield text
