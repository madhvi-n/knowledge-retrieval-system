"""Claude over the Messages API (REST, streamed). Claude has no embeddings, so this only answers."""

import json
import os
from collections.abc import Iterator, Sequence
from typing import Any

import httpx

from core.providers.base import ModelProvider
from core.search.base import Vector

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"


class AnthropicProvider(ModelProvider):
    name = "anthropic"

    def __init__(self, api_key: str | None = None, *, url: str = API_URL, client: httpx.Client | None = None):
        key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        self._url = url
        self._headers = {"x-api-key": key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        self._client = client or httpx.Client(timeout=httpx.Timeout(60, connect=10))

    def embed(self, texts: Sequence[str], *, model: str, dim: int) -> Vector:
        raise RuntimeError("Claude can't create embeddings. Set EMBEDDING_PROVIDER to huggingface or gemini.")

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
        }
        with self._client.stream("POST", self._url, headers=self._headers, json=body) as r:
            if r.status_code in (401, 403):
                raise RuntimeError("Anthropic rejected the API key. Check ANTHROPIC_API_KEY.")
            r.raise_for_status()
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:].strip())
                if event.get("type") == "error":
                    raise RuntimeError(f"Anthropic error: {(event.get('error') or {}).get('type', 'unknown')}")
                delta = event.get("delta") or {}
                if (
                    event.get("type") == "content_block_delta"
                    and delta.get("type") == "text_delta"
                    and delta.get("text")
                ):
                    yield delta["text"]
