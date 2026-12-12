"""Answer a question as a stream of JSON lines, and save the result.

Events, in order: stage (x4), sources, [notice], delta (many), done. Or an error, after which
nothing else is sent. A cached answer skips the stages and sends sources, a notice, one delta and
done. Nothing here logs question, answer or passage text.
"""

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.settings_store import answer_model_for
from core import telemetry
from core.answer import Delta, Done, Turn, answer_stream, build_system_prompt, build_user_prompt
from core.chunking import count_tokens
from core.evidence import supporting_sentence
from core.memory import summarise
from core.pricing import cost_usd
from core.rerank import select_passages
from core.search.base import SearchHit
from db.models import Conversation, Document, Message, MessageSource, UsageEvent

log = logging.getLogger("retriv.ask")

SEARCH_DOWN = "The search service isn't responding. Try again in a moment."
REBUILDING = "The search index is being rebuilt after a settings change. Try again in a few minutes."
ANSWER_DOWN = "The answer service isn't responding. Try again in a moment."


def event(name: str, /, **fields: Any) -> bytes:
    return (json.dumps({"event": name, **fields}, default=str) + "\n").encode()


@dataclass
class AskRun:
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    question: str
    allowed: dict[str, str]  # collection id -> name; never "all"
    history: list[Turn] = field(default_factory=list)  # earlier turns, oldest first
    rerank: bool | None = None


def source_dict(n: int, hit: SearchHit, highlight: str | None = None) -> dict[str, Any]:
    c = hit.chunk
    return {
        "n": n,
        "chunk_id": c.id,
        "document_id": c.document_id,
        "version_id": c.version_id,
        "document": c.document_name,
        "page": c.page,
        "heading_path": c.heading_path,
        "text": c.text,
        "highlight": highlight,
        "dense_rank": hit.dense_rank,
        "dense_score": hit.dense_score,
        "sparse_rank": hit.sparse_rank,
        "sparse_score": hit.sparse_score,
        "fused_rank": hit.fused_rank,
        "rrf_score": hit.rrf_score,
        "relevance": hit.relevance,
        "final_rank": hit.final_rank,
    }


def cache_key(question: str, allowed: dict[str, str], index_token: str, fingerprint: str) -> str:
    """Includes the collection set and the index version, so one user's answer is never served to
    someone who may read different collections, nor after the documents changed."""
    normal = " ".join(question.casefold().split())
    raw = json.dumps([normal, sorted(allowed), index_token, fingerprint])
    return hashlib.sha256(raw.encode()).hexdigest()


def _current(db: Session, pairs: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """The (document id, version id) pairs that are still a live document's current version."""
    ids = {uuid.UUID(d) for d, _ in pairs if re.fullmatch(r"[0-9a-f-]{36}", d)}
    rows = db.execute(
        select(Document.id, Document.current_version_id).where(Document.id.in_(ids), Document.deleted_at.is_(None))
    )
    return {(str(d), str(v)) for d, v in rows}


def current_hits(db: Session, hits: list[SearchHit]) -> list[SearchHit]:
    """Drop passages of removed documents and of versions that are not current (see docs/decisions.md)."""
    live = _current(db, {(h.chunk.document_id, h.chunk.version_id) for h in hits})
    return [h for h in hits if (h.chunk.document_id, h.chunk.version_id) in live]


def _save_answer(
    db: Session,
    run: AskRun,
    *,
    text: str,
    sources: list[dict[str, Any]],
    cited: list[int],
    model: str,
    provider: str,
    cached: bool,
    abstained: bool,
    latency_ms: int,
    ttft_ms: int | None,
    now: Any,
) -> uuid.UUID:
    message = Message(
        conversation_id=run.conversation_id,
        role="assistant",
        text=text,
        model=model,
        provider=provider,
        cached=cached,
        abstained=abstained,
        latency_ms=latency_ms,
        ttft_ms=ttft_ms,
    )
    db.add(message)
    db.flush()
    for s in sources:
        db.add(
            MessageSource(
                message_id=message.id,
                n=s["n"],
                chunk_id=uuid.UUID(s["chunk_id"]),
                cited=s["n"] in cited,
                dense_rank=s["dense_rank"],
                sparse_rank=s["sparse_rank"],
                fused_rank=s["fused_rank"],
                final_rank=s["final_rank"],
                scores={k: s[k] for k in ("dense_score", "sparse_score", "rrf_score", "relevance")},
                highlight=s["highlight"],
            )
        )
    conversation = db.get(Conversation, run.conversation_id)
    if conversation is not None:
        conversation.updated_at = now
    db.commit()
    return message.id


def _usage(
    state: Any, run: AskRun, *, kind: str, provider: str, model: str, tokens_in: int, tokens_out: int
) -> UsageEvent:
    return UsageEvent(
        user_id=run.user_id,
        collection_ids=list(run.allowed),
        kind=kind,
        provider=provider,
        model=model,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        cost_usd=cost_usd(model, tokens_in, tokens_out, state.settings.model_prices),
        created_at=state.clock(),
    )


def _memory_summary(retrieval: Any, db: Session, run: AskRun, provider: Any) -> str | None:
    """Fold turns that fell out of the memory window into the conversation's summary."""
    window = retrieval.memory_window * 2
    conversation = db.get(Conversation, run.conversation_id)
    if conversation is None or window == 0 or len(run.history) <= window:
        return None
    older = run.history[:-window]
    if len(older) > conversation.summarised_count:
        try:
            conversation.summary = summarise(
                provider,
                retrieval.answer_model,
                conversation.summary,
                older[conversation.summarised_count :],
            )
            conversation.summarised_count = len(older)
            db.commit()
        except Exception as e:  # noqa: BLE001 - carry on with the older summary
            db.rollback()
            log.warning("summary_failed error=%s", type(e).__name__)
    return conversation.summary


def ask_events(state: Any, run: AskRun) -> Iterator[bytes]:
    started = time.perf_counter()

    def ev(name: str, **fields: Any) -> bytes:
        return event(name, conversation_id=run.conversation_id, **fields)

    def elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    retrieval = state.settings_store.retrieval
    # After switching ANSWER_PROVIDER the stored model name may belong to another vendor; use this one's default.
    retrieval = retrieval.model_copy(
        update={"answer_model": answer_model_for(state.settings.answerer_name, retrieval.answer_model)}
    )
    do_rerank = retrieval.rerank if run.rerank is None else run.rerank
    prompt = state.settings_store.system_prompt
    backend, token = state.index.current()
    ttl = retrieval.answer_cache_seconds
    first_turn = not run.history
    fingerprint = f"{retrieval.model_dump_json()}|{do_rerank}|{prompt}"
    key = cache_key(run.question, run.allowed, token, fingerprint) if ttl and first_turn else None

    with state.sessionmaker() as db:
        if key and run.allowed:
            with telemetry.span("cache") as cache_span:
                cached = state.cache.get(key)
                cache_span.set_attribute("cache.hit", cached is not None)
            pairs = {(s["document_id"], s["version_id"]) for s in cached["sources"]} if cached else set()
            if cached and pairs <= _current(db, pairs):
                yield ev("sources", passages=cached["sources"])
                yield event(
                    "notice", kind="cached", message="This answer was reused from an earlier identical question."
                )
                yield event("delta", text=cached["text"])
                message_id = _save_answer(
                    db, run, text=cached["text"], sources=cached["sources"], cited=cached["cited"],
                    model=cached["model"], provider=cached["provider"], cached=True, abstained=False,
                    latency_ms=elapsed(), ttft_ms=elapsed(), now=state.clock(),
                )  # fmt: skip
                telemetry.count("answers", provider=cached["provider"], cached=True)
                yield ev(
                    "done", message_id=message_id, cited=cached["cited"],
                    model=cached["model"], provider=cached["provider"], latency_ms=elapsed(), ttft_ms=elapsed(),
                    abstained=False, text=cached["text"],
                    highlights={str(s["n"]): s["highlight"] for s in cached["sources"] if s["highlight"]},
                )  # fmt: skip
                return

        passages: list[SearchHit] = []
        embed_tokens, embedder_name = 0, ""
        if run.allowed:
            yield ev("stage", stage="searching_meaning")
            try:
                with telemetry.span("embed", model=retrieval.embedding_model, dim=retrieval.embedding_dim):
                    vector = state.models.embedder().embed(
                        [run.question], model=retrieval.embedding_model, dim=retrieval.embedding_dim
                    )[0]
            except Exception as e:  # noqa: BLE001
                log.error("embed_failed error=%s", type(e).__name__)
                telemetry.count("errors", code="search_unavailable")
                yield ev("error", code="search_unavailable", message=SEARCH_DOWN)
                return
            embedder_name = getattr(state.models.embedder(), "name", state.settings.embedder_name)
            embed_tokens = count_tokens(run.question)  # estimated: providers do not report tokens
            if getattr(backend, "dim", retrieval.embedding_dim) != retrieval.embedding_dim:
                telemetry.count("errors", code="index_rebuilding")
                yield ev("error", code="index_rebuilding", message=REBUILDING)
                return
            yield ev("stage", stage="searching_keywords")
            with telemetry.span("search", collections=len(run.allowed)) as search_span, state.index.lock:
                hits = backend.hybrid(
                    run.question, vector, list(run.allowed), retrieval.top_k_dense, retrieval.top_k_sparse,
                    retrieval.top_k_fused, retrieval.rrf_k,
                )  # fmt: skip
                search_span.set_attribute("hits", len(hits))
            yield ev("stage", stage="merging")
            with telemetry.span("rerank", rerank=do_rerank, candidates=len(hits)) as rerank_span:
                passages = select_passages(
                    current_hits(db, hits), vector, rerank=do_rerank,
                    threshold=retrieval.relevance_threshold, top_k=retrieval.top_k_final,
                )  # fmt: skip
                rerank_span.set_attribute("kept", len(passages))
        sources = [source_dict(h.final_rank or n, h) for n, h in enumerate(passages, start=1)]
        yield ev("sources", passages=sources)

        yield ev("stage", stage="writing")
        provider = state.models.answerer()
        summary = _memory_summary(retrieval, db, run, provider) if passages else None
        text, notified, ttft = "", False, None
        result = None
        generating = telemetry.start("generate", model=retrieval.answer_model, passages=len(passages))
        try:
            for item in answer_stream(
                provider, retrieval, question=run.question, passages=passages, history=run.history,
                collection_names=list(run.allowed.values()), system_prompt=prompt, summary=summary,
            ):  # fmt: skip
                if isinstance(item, Delta):
                    if not notified and provider.fallback_used:
                        notified = True
                        yield event(
                            "notice",
                            kind="fallback_used",
                            message="The usual model didn't respond, so a backup model wrote this answer.",
                        )
                    ttft = elapsed() if ttft is None else ttft
                    yield event("delta", text=item.text)
                elif isinstance(item, Done):
                    result = item.result
        except Exception as e:  # noqa: BLE001
            log.error("answer_failed error=%s", type(e).__name__)
            generating.end(error=type(e).__name__)
            telemetry.count("errors", code="answer_unavailable")
            yield ev("error", code="answer_unavailable", message=ANSWER_DOWN)
            return
        assert result is not None
        generating.set(
            provider=result.provider, model=result.model, abstained=result.abstained,
            fallback=provider.fallback_used, cited=len(result.cited), invalid_citations=len(result.invalid_citations),
        )  # fmt: skip
        generating.end()
        text = result.text
        for s in sources:
            if s["n"] in result.cited:
                s["highlight"] = supporting_sentence(s["text"], text, s["n"])
        if run.allowed:
            db.add(
                _usage(
                    state, run, kind="embed", provider=embedder_name,
                    model=retrieval.embedding_model, tokens_in=embed_tokens, tokens_out=0,
                )
            )  # fmt: skip
        if not result.abstained:
            # Token counts are ESTIMATES (providers report none): system prompt and prompt in, answer out.
            prompt_text = build_user_prompt(
                run.question, passages, run.history, window=retrieval.memory_window, summary=summary
            )
            answer_usage = _usage(
                state, run, kind="answer", provider=result.provider, model=result.model,
                tokens_in=count_tokens(build_system_prompt(prompt)) + count_tokens(prompt_text),
                tokens_out=count_tokens(text),
            )  # fmt: skip
            db.add(answer_usage)
            telemetry.count("cost", answer_usage.cost_usd, provider=result.provider, model=result.model)
        message_id = _save_answer(
            db, run, text=text, sources=sources, cited=result.cited, model=result.model, provider=result.provider,
            cached=False, abstained=result.abstained, latency_ms=elapsed(), ttft_ms=ttft, now=state.clock(),
        )  # fmt: skip
        if key and not result.abstained and not provider.fallback_used:
            state.cache.set(
                key,
                {
                    "text": text,
                    "cited": result.cited,
                    "model": result.model,
                    "provider": result.provider,
                    "sources": sources,
                },
                ttl,
            )
        telemetry.count("answers", provider=result.provider, cached=False, abstained=result.abstained)
        telemetry.record("answer_time", elapsed(), provider=result.provider)
        if ttft is not None:
            telemetry.record("ttft", ttft, provider=result.provider)
        if result.abstained:
            telemetry.count("abstentions")
        if provider.fallback_used:
            telemetry.count("fallbacks", provider=result.provider)
        if result.invalid_citations:
            telemetry.count("citation_invalid", len(result.invalid_citations))
        yield ev(
            "done", message_id=message_id, cited=result.cited,
            model=result.model, provider=result.provider, latency_ms=elapsed(), ttft_ms=ttft,
            abstained=result.abstained, text=text,
            highlights={str(s["n"]): s["highlight"] for s in sources if s["highlight"]},
        )  # fmt: skip
