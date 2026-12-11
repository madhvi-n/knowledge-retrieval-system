"""Plain readers for local experiments (the CLI). Uploads go through the sandboxed readers in core/parsing/sandbox.py."""

from pathlib import Path

from pypdf import PdfReader


def read_pages(path: Path | str) -> list[tuple[int | None, str]]:
    """(page number, text) pairs. PDFs are numbered from 1; text files have no pages."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(path))
        return [(n, page.extract_text() or "") for n, page in enumerate(reader.pages, start=1)]
    if suffix in {".txt", ".md"}:
        return [(None, path.read_text(encoding="utf-8", errors="ignore"))]
    raise ValueError(f"unsupported file type: {suffix}")
