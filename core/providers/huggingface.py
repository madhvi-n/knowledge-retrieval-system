"""Embeddings from a Hugging Face model that runs on this machine (fastembed, ONNX). No API key, no network
once the model files are in place: the Docker image downloads them at build time."""

from collections.abc import Iterator, Sequence
from typing import Any

import numpy as np

from core.providers.base import ModelProvider
from core.search.base import Vector

# Models we allow, and the fixed size of the vector each one makes.
MODEL_DIMS = {
    "BAAI/bge-small-en-v1.5": 384,
    "BAAI/bge-base-en-v1.5": 768,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
}


class HuggingFaceProvider(ModelProvider):
    name = "huggingface"

    def __init__(self, cache_dir: str | None = None, loader: Any = None):
        self._cache_dir = cache_dir or None
        self._loader = loader
        self._models: dict[str, Any] = {}

    def _model(self, name: str) -> Any:
        if name not in self._models:
            if self._loader is not None:
                self._models[name] = self._loader(name)
            else:
                from fastembed import TextEmbedding

                try:
                    self._models[name] = TextEmbedding(model_name=name, cache_dir=self._cache_dir)
                except Exception as e:  # noqa: BLE001 - usually the files are missing and downloads are off
                    raise RuntimeError(
                        f"The model {name} isn't available on this machine ({type(e).__name__}). "
                        f"Rebuild the image with --build-arg EMBED_MODEL={name}."
                    ) from e
        return self._models[name]

    def embed(self, texts: Sequence[str], *, model: str, dim: int) -> Vector:
        if model not in MODEL_DIMS:
            raise ValueError(f"{model} isn't a supported local model. Choose one of: {', '.join(MODEL_DIMS)}.")
        if dim != MODEL_DIMS[model]:
            raise ValueError(
                f"{model} makes vectors of size {MODEL_DIMS[model]}, not {dim}. Set the embedding size to match."
            )
        if not texts:
            return np.zeros((0, dim), dtype=np.float32)
        vectors = np.array(list(self._model(model).embed(list(texts))), dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return (vectors / np.maximum(norms, 1e-9)).astype(np.float32)

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        raise RuntimeError(
            "The local Hugging Face provider only creates embeddings. Set ANSWER_PROVIDER to anthropic or gemini."
        )
