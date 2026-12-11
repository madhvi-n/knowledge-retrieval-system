"""Offline provider for tests and local demos. Not a model: no network, fully deterministic.

Embeddings hash words into buckets, so texts that share words are close. The "answer" quotes
the first sentence of each numbered passage and cites it, which exercises the citation path.
"""

import hashlib
import re
from collections.abc import Iterator, Sequence

import numpy as np

from core.providers.base import ModelProvider
from core.search.base import Vector

_WORD = re.compile(r"[a-z0-9]+")
_PASSAGE = re.compile(r"^\[(\d+)\] [^\n]*\n<<<(PASSAGE-\w+)\n(.*?)\n\2>>>", re.M | re.S)


class FakeProvider(ModelProvider):
    name = "fake"

    def embed(self, texts: Sequence[str], *, model: str, dim: int) -> Vector:
        out = np.zeros((len(texts), dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in _WORD.findall(text.lower()):
                digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
                bucket = int.from_bytes(digest[:4], "big") % dim
                out[row, bucket] += 1.0 if digest[4] % 2 else -1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return (out / np.maximum(norms, 1e-9)).astype(np.float32)

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        parts = []
        for number, _fence, body in list(_PASSAGE.findall(prompt))[:2]:
            sentences = re.split(r"(?<=[.!?])\s+", body.strip())
            first = next((x for x in sentences if len(x.split()) >= 5), sentences[0])[:240]
            parts.append(f"{first} [{number}]")
        yield " ".join(parts) if parts else "The passages do not say."
