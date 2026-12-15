"""The embedding model must be the exact files we pinned (scripts/verify_model.py, models.lock.json)."""

import hashlib
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).parents[2]
spec = importlib.util.spec_from_file_location("verify_model", ROOT / "scripts" / "verify_model.py")
assert spec and spec.loader
verify_model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_model)

SOURCE = "Acme/tiny-model"


def cache_with(tmp_path: Path, files: dict[str, bytes], revision: str = "abc123") -> Path:
    folder = tmp_path / "models--Acme--tiny-model" / "snapshots" / revision
    folder.mkdir(parents=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return tmp_path


def lock_for(files: dict[str, bytes], revision: str = "abc123") -> dict[str, dict[str, object]]:
    return {
        "tiny": {
            "source": SOURCE,
            "revision": revision,
            "files": {n: hashlib.sha256(d).hexdigest() for n, d in files.items()},
        }
    }


FILES = {"model.onnx": b"weights", "tokenizer.json": b"{}"}


def test_the_pinned_model_passes(tmp_path: Path) -> None:
    assert verify_model.verify("tiny", lock_for(FILES), cache_with(tmp_path, FILES)) == []


def test_changed_weights_are_caught(tmp_path: Path) -> None:
    problems = verify_model.verify("tiny", lock_for(FILES), cache_with(tmp_path, {**FILES, "model.onnx": b"poisoned"}))
    assert problems == ["model.onnx has a different checksum"]


def test_a_new_revision_a_missing_file_and_an_extra_file_are_caught(tmp_path: Path) -> None:
    served = {"model.onnx": b"weights", "extra.bin": b"?"}  # tokenizer.json gone, extra.bin new
    problems = verify_model.verify("tiny", lock_for(FILES), cache_with(tmp_path, served, revision="def456"))
    assert any("revision is def456" in p for p in problems)
    assert "tokenizer.json is missing" in problems and "extra.bin is not in the lock" in problems


def test_a_model_that_is_not_in_the_lock_is_refused(tmp_path: Path) -> None:
    assert "not in models.lock.json" in verify_model.verify("other", lock_for(FILES), tmp_path)[0]


def test_the_real_lock_pins_the_default_model_to_a_revision_and_checksums() -> None:
    entry = json.loads((ROOT / "models.lock.json").read_text())["BAAI/bge-small-en-v1.5"]
    assert len(entry["revision"]) == 40 and entry["source"] == "Qdrant/bge-small-en-v1.5-onnx-Q"
    assert all(len(h) == 64 for h in entry["files"].values()) and "model_optimized.onnx" in entry["files"]
