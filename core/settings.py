"""Retrieval and answer settings: defaults and allowed ranges from the build spec."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RetrievalSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = Field(default=1536, ge=128, le=3072)

    chunk_size: int = Field(default=512, ge=128, le=2048)  # tokens
    chunk_overlap: int = Field(default=64, ge=0, le=256)  # tokens

    top_k_dense: int = Field(default=10, ge=1, le=50)
    top_k_sparse: int = Field(default=10, ge=1, le=50)
    top_k_fused: int = Field(default=10, ge=1, le=100)
    top_k_final: int = Field(default=5, ge=1, le=20)
    rrf_k: int = Field(default=60, ge=1, le=200)

    rerank: bool = True
    # Provisional until the evals in milestone 8 set it: 0 keeps every passage, so the
    # answer abstains only when nothing at all was found.
    relevance_threshold: float = Field(default=0.0, ge=0.0, le=1.0)

    answer_model: str = "gemini-3.5-flash-lite"
    max_answer_tokens: int = Field(default=1024, ge=256, le=8192)
    memory_window: int = Field(default=6, ge=0, le=20)
    answer_cache_seconds: Literal[0, 900, 3600, 86400] = 3600  # off, 15 min, 1 hour, 1 day

    @model_validator(mode="after")
    def _overlap_smaller_than_chunk(self) -> "RetrievalSettings":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self
