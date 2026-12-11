"""Ingest pages into a backend and answer questions from it."""

import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from core.answer import DEFAULT_SYSTEM_PROMPT, Delta, Done, Turn, answer_stream
from core.chunking import chunk_pages
from core.providers.base import ModelProvider
from core.rerank import select_passages
from core.search.base import Chunk, SearchBackend, SearchHit
from core.settings import RetrievalSettings

EMBED_BATCH = 32
_NAMESPACE = uuid.UUID("6f1c3c0e-8f5a-4c55-9a53-0d2b4f6a7e11")


def chunk_id(scope_id: str, ordinal: int) -> str:
    """Stable passage id: the same document (or version) indexed again gets the same ids."""
    return str(uuid.uuid5(_NAMESPACE, f"{scope_id}:{ordinal}"))


@dataclass
class Retrieved:
    """Emitted once, before the answer text: what was found and what was kept."""

    merged: list[SearchHit]  # after fusion, before reranking
    passages: list[SearchHit]  # sent to the model, in final order


def index_pages(
    backend: SearchBackend,
    provider: ModelProvider,
    settings: RetrievalSettings,
    *,
    collection_id: str,
    document_id: str,
    document_name: str,
    pages: Sequence[tuple[int | None, str]],
) -> int:
    """Chunk, embed and add a document's pages. Returns the number of passages."""
    pieces = chunk_pages(pages, size=settings.chunk_size, overlap=settings.chunk_overlap)
    for start in range(0, len(pieces), EMBED_BATCH):
        batch = pieces[start : start + EMBED_BATCH]
        vectors = provider.embed([p.text for p in batch], model=settings.embedding_model, dim=settings.embedding_dim)
        chunks = [
            Chunk(
                id=chunk_id(document_id, p.ordinal),
                collection_id=collection_id,
                document_id=document_id,
                document_name=document_name,
                page=p.page,
                heading_path=p.heading_path,
                ordinal=p.ordinal,
                text=p.text,
                token_count=p.token_count,
            )
            for p in batch
        ]
        backend.add(chunks, vectors)
    return len(pieces)


def ask(
    backend: SearchBackend,
    provider: ModelProvider,
    settings: RetrievalSettings,
    *,
    question: str,
    allowed_collections: Mapping[str, str],  # id -> name; required, never "all"
    history: Sequence[Turn] = (),
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    summary: str | None = None,
) -> Iterator[Retrieved | Delta | Done]:
    """Search the allowed collections, pick passages, stream the answer."""
    merged: list[SearchHit] = []
    passages: list[SearchHit] = []
    if allowed_collections:
        query_vector = provider.embed([question], model=settings.embedding_model, dim=settings.embedding_dim)[0]
        merged = backend.hybrid(
            question,
            query_vector,
            list(allowed_collections),
            settings.top_k_dense,
            settings.top_k_sparse,
            settings.top_k_fused,
            settings.rrf_k,
        )
        passages = select_passages(
            merged,
            query_vector,
            rerank=settings.rerank,
            threshold=settings.relevance_threshold,
            top_k=settings.top_k_final,
        )
    yield Retrieved(merged, passages)
    yield from answer_stream(
        provider,
        settings,
        question=question,
        passages=passages,
        history=history,
        collection_names=list(allowed_collections.values()),
        system_prompt=system_prompt,
        summary=summary,
    )
