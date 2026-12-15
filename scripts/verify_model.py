"""Check that a downloaded embedding model is exactly the one we tested with.

    python scripts/verify_model.py BAAI/bge-small-en-v1.5          # fails if anything differs from models.lock.json
    python scripts/verify_model.py BAAI/bge-small-en-v1.5 --update  # prints a new lock entry (a maintainer reviews it)

fastembed downloads the model from Hugging Face by name, so what the Hub serves today is what we would otherwise ship.
Retrieval depends on the exact weights (the relevance threshold is tuned to them), so the image build and CI compare the
files' SHA-256 with the lock and stop on any difference. Cache location: FASTEMBED_CACHE_PATH, else fastembed's default.
"""

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# In the repository the lock is one folder up; in the image build it is copied next to this script.
LOCK = next(
    (p for p in (HERE / "models.lock.json", HERE.parent / "models.lock.json") if p.exists()), HERE / "models.lock.json"
)


def cache_dir() -> Path:
    return Path(os.environ.get("FASTEMBED_CACHE_PATH") or Path(tempfile.gettempdir()) / "fastembed_cache")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot(source: str, cache: Path) -> tuple[str, Path]:
    """The cached snapshot of a Hugging Face repo: its revision and folder."""
    folder = cache / f"models--{source.replace('/', '--')}" / "snapshots"
    found = sorted(p for p in folder.glob("*") if p.is_dir()) if folder.is_dir() else []
    if len(found) != 1:
        raise SystemExit(f"expected one cached snapshot of {source} under {folder}, found {len(found)}")
    return found[0].name, found[0]


def measure(source: str, cache: Path) -> dict[str, object]:
    revision, folder = snapshot(source, cache)
    files = {p.name: sha256(p) for p in sorted(folder.iterdir()) if p.is_file()}
    return {"source": source, "revision": revision, "files": files}


def verify(model: str, lock: dict[str, dict[str, object]], cache: Path) -> list[str]:
    """What differs from the lock, in plain words; an empty list means the model is the one we pinned."""
    if model not in lock:
        return [f"{model} is not in models.lock.json: add it with --update after checking it"]
    expected = lock[model]
    actual = measure(str(expected["source"]), cache)
    problems = []
    if actual["revision"] != expected["revision"]:
        problems.append(f"revision is {actual['revision']}, the lock says {expected['revision']}")
    want, got = dict(expected["files"]), dict(actual["files"])  # type: ignore[call-overload]
    for name in sorted(set(want) | set(got)):
        if name not in got:
            problems.append(f"{name} is missing")
        elif name not in want:
            problems.append(f"{name} is not in the lock")
        elif want[name] != got[name]:
            problems.append(f"{name} has a different checksum")
    return problems


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    model, update = argv[0], "--update" in argv[1:]
    lock = json.loads(LOCK.read_text()) if LOCK.exists() else {}
    if update:
        source = (
            input("Hugging Face repo that fastembed uses for it: ").strip()
            if model not in lock
            else lock[model]["source"]
        )
        print(json.dumps({model: measure(str(source), cache_dir())}, indent=2))
        return 0
    problems = verify(model, lock, cache_dir())
    for problem in problems:
        print(f"model check failed: {problem}", file=sys.stderr)
    if not problems:
        print(f"{model}: matches models.lock.json")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
