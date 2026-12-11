"""Entry point of the parsing subprocess: `python -m core.parsing.runner <kind> <path> <max_pages>`.

Prints one JSON object on stdout. It runs with no secrets in its environment, no sockets,
and (on Linux) a memory ceiling and a CPU-time ceiling; the parent adds a wall-clock timeout.
"""

import json
import os
import socket
import sys
from pathlib import Path
from typing import Any

from core.parsing.errors import ParseError


def lock_down(memory_mb: int, cpu_seconds: int) -> None:
    """Best effort inside the process. Stronger network isolation is the container's job (see docs/decisions.md)."""

    def blocked(*_: Any, **__: Any) -> Any:
        raise OSError("network access is not allowed while reading a file")

    class BlockedSocket(socket.socket):
        """A subclass, not a function: libraries imported later still subclass `socket.socket`."""

        def __init__(self, *_: Any, **__: Any) -> None:
            blocked()

    socket.socket = BlockedSocket  # type: ignore[misc]
    socket.create_connection = blocked
    socket.getaddrinfo = blocked
    socket.gethostbyname = blocked
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        if sys.platform.startswith("linux"):  # macOS does not enforce an address-space limit
            limit = memory_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass


def main(argv: list[str]) -> int:
    kind, path, max_pages = argv[1], Path(argv[2]), int(argv[3])
    lock_down(int(os.environ.get("PARSE_MEMORY_MB", "1024")), int(os.environ.get("PARSE_CPU_SECONDS", "60")))
    from core.parsing.readers import parse

    try:
        parsed = parse(path, kind, max_pages)
        out: dict[str, Any] = {
            "pages": parsed.pages,
            "page_count": parsed.page_count,
            "blank_pages": parsed.blank_pages,
        }
        code = 0
    except ParseError as e:
        out, code = {"error": {"code": e.code, "message": e.message}}, 2
    except MemoryError:
        out = {"error": {"code": "too_large", "message": "This file is too large or complex to read."}}
        code = 2
    sys.stdout.write(json.dumps(out))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
