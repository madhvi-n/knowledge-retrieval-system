"""Run a reader in a separate, locked-down Python process and bring back the text."""

import json
import os
import subprocess
import sys
from pathlib import Path

from core.parsing.errors import ParseError
from core.parsing.readers import Parsed

_ROOT = Path(__file__).resolve().parents[2]  # the folder that holds `core`


def parse_in_sandbox(
    path: Path | str, kind: str, *, max_pages: int, timeout_seconds: int = 60, memory_mb: int = 1024
) -> Parsed:
    # Nothing from the parent's environment (database URL, API keys, ...) reaches the parser.
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(_ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PARSE_MEMORY_MB": str(memory_mb),
        "PARSE_CPU_SECONDS": str(timeout_seconds),
    }
    try:
        done = subprocess.run(
            [sys.executable, "-m", "core.parsing.runner", kind, str(path), str(max_pages)],
            capture_output=True,
            timeout=timeout_seconds,
            env=env,
            cwd=str(_ROOT),
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise ParseError(
            f"Reading this file took longer than {timeout_seconds} seconds, so it was stopped.", code="timeout"
        ) from None
    try:
        result = json.loads(done.stdout)
    except ValueError:
        # No answer at all: the process was killed (memory or CPU limit) or crashed.
        raise ParseError(
            "This file couldn't be read. It may be damaged, or too large or complex.", code="unreadable"
        ) from None
    if "error" in result:
        raise ParseError(result["error"]["message"], code=result["error"]["code"])
    return Parsed(
        pages=[(p, t) for p, t in result["pages"]], page_count=result["page_count"], blank_pages=result["blank_pages"]
    )
