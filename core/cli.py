"""Command-line experiments: index files into a local folder, then ask questions.

uv run --env-file .env python -m core.cli files/guide.pdf          # index, then chat
python -m core.cli --provider fake --question "What is AI?"        # offline, no API key
"""

import argparse
import sys
import uuid
from pathlib import Path

from core.answer import Delta, Done, Turn
from core.parsing.basic import read_pages
from core.pipeline import Retrieved, ask, index_pages
from core.providers import get_provider
from core.search.base import SearchHit
from core.search.local import LocalBackend
from core.settings import RetrievalSettings

COLLECTION = ("default", "Default")


def _arrow(hit: SearchHit) -> str:
    if hit.final_rank is None:
        return " "
    moved = hit.fused_rank - hit.final_rank
    return f"+{moved}" if moved > 0 else (str(moved) if moved < 0 else "=")


def _print_sources(event: Retrieved) -> None:
    print(f"\nFound {len(event.merged)} merged, kept {len(event.passages)}:")
    print("  #  before  move  meaning  keywords  relevance  document / page")
    for hit in event.passages:
        c = hit.chunk
        print(
            f" [{hit.final_rank}]  {hit.fused_rank:>5}  {_arrow(hit):>4}  "
            f"{_fmt(hit.dense_rank, hit.dense_score)}  {_fmt(hit.sparse_rank, hit.sparse_score)}  "
            f"{hit.relevance:>9.3f}  {c.document_name} p.{c.page or '-'}"
        )


def _fmt(rank: int | None, score: float | None) -> str:
    return f"{'#' + str(rank) + ' ' + format(score, '.2f'):>8}" if rank else f"{'-':>8}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Retriv retrieval experiments")
    parser.add_argument("files", nargs="*", type=Path, help="PDF, TXT or MD files to index")
    parser.add_argument("--index-dir", type=Path, default=Path(".index"))
    parser.add_argument("--provider", choices=["gemini", "fake"], default="gemini")
    parser.add_argument("--no-rerank", action="store_true")
    parser.add_argument("--question", help="ask once and exit")
    args = parser.parse_args(argv)

    settings = RetrievalSettings(rerank=not args.no_rerank)
    provider = get_provider(args.provider)

    if args.files:
        backend = LocalBackend(settings.embedding_dim)
        for path in args.files:
            n = index_pages(
                backend,
                provider,
                settings,
                collection_id=COLLECTION[0],
                document_id=str(uuid.uuid4()),
                document_name=path.name,
                pages=read_pages(path),
            )
            print(f"Indexed {path.name}: {n} passages")
        backend.save(args.index_dir)
    elif (args.index_dir / "chunks.json").exists():
        backend = LocalBackend.load(args.index_dir)
        if backend.dim != settings.embedding_dim:
            print("The saved index uses a different embedding size. Index the files again.")
            return 1
    else:
        print("Give at least one file to index, or an --index-dir that already has an index.")
        return 1

    history: list[Turn] = []
    questions = [args.question] if args.question else None
    while True:
        if questions is not None:
            if not questions:
                return 0
            question = questions.pop(0)
        else:
            try:
                question = input("\n[You] ").strip()
            except (EOFError, KeyboardInterrupt):
                return 0
            if question.lower() in {"quit", "exit"}:
                return 0
            if not question:
                continue
        text = ""
        for event in ask(
            backend, provider, settings, question=question, allowed_collections=dict([COLLECTION]), history=history
        ):
            if isinstance(event, Retrieved):
                _print_sources(event)
                print("\nAnswer:")
            elif isinstance(event, Delta):
                print(event.text, end="", flush=True)
            elif isinstance(event, Done):
                text = event.result.text
                print(f"\n\n({event.result.latency_ms} ms, cited: {event.result.cited})")
        history += [Turn("user", question), Turn("assistant", text)]


if __name__ == "__main__":
    sys.exit(main())
