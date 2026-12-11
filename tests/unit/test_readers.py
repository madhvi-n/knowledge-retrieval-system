"""Readers run through the real sandbox, so these also prove the subprocess path works."""

import subprocess
import sys
from pathlib import Path

import pytest

from core.chunking import chunk_pages
from core.parsing import detect as d
from core.parsing.errors import ParseError
from core.parsing.sandbox import parse_in_sandbox
from tests import files


def read(tmp_path: Path, data: bytes, kind: str, *, max_pages: int = 1000) -> object:
    path = tmp_path / "upload"
    path.write_bytes(data)
    return parse_in_sandbox(path, kind, max_pages=max_pages, timeout_seconds=60)


def test_pdf_pages_are_numbered_and_text_is_read(tmp_path: Path) -> None:
    parsed = read(tmp_path, files.pdf_bytes(), d.PDF)
    assert parsed.page_count == len(parsed.pages) > 1  # type: ignore[attr-defined]
    assert [n for n, _ in parsed.pages][:2] == [1, 2]  # type: ignore[attr-defined]
    assert parsed.blank_pages == []  # type: ignore[attr-defined]
    assert "robotics" in " ".join(t for _, t in parsed.pages).lower()  # type: ignore[attr-defined]


def test_pdf_pages_without_text_are_reported_for_recognition(tmp_path: Path) -> None:
    parsed = read(tmp_path, files.mixed_pdf(), d.PDF)
    assert parsed.blank_pages == [2]  # type: ignore[attr-defined]
    assert parsed.pages[1] == (2, "")  # type: ignore[attr-defined]


def test_encrypted_pdf_is_refused_with_a_plain_reason(tmp_path: Path) -> None:
    with pytest.raises(ParseError, match="password-protected") as e:
        read(tmp_path, files.encrypted_pdf(), d.PDF)
    assert e.value.code == "encrypted"


def test_damaged_pdf_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ParseError, match="damaged"):
        read(tmp_path, b"%PDF-1.7\n1 0 obj\n<< /Broken", d.PDF)


def test_page_limit_is_enforced(tmp_path: Path) -> None:
    with pytest.raises(ParseError, match="limit is 1") as e:
        read(tmp_path, files.blank_pdf(3), d.PDF, max_pages=1)
    assert e.value.code == "too_many_pages"


def test_docx_headings_tables_and_text(tmp_path: Path) -> None:
    parsed = read(tmp_path, files.docx_bytes(), d.DOCX)
    ((page, text),) = parsed.pages  # type: ignore[attr-defined]
    assert page is None and parsed.page_count is None  # type: ignore[attr-defined]
    assert "# Leave policy" in text and "## Expenses" in text
    assert "- Hotel | two hundred dollars a night" in text
    assert files.LEAVE in text


def test_pptx_one_page_per_slide_with_notes(tmp_path: Path) -> None:
    parsed = read(tmp_path, files.pptx_bytes(), d.PPTX)
    assert parsed.page_count == 2  # type: ignore[attr-defined]
    assert [n for n, _ in parsed.pages] == [1, 2]  # type: ignore[attr-defined]
    first = parsed.pages[0][1]  # type: ignore[attr-defined]
    assert "# Roadmap" in first and "third quarter" in first and "Speaker notes: Mention the pilot" in first


def test_xlsx_one_page_per_sheet_skipping_empty_rows(tmp_path: Path) -> None:
    parsed = read(tmp_path, files.xlsx_bytes(), d.XLSX)
    assert parsed.page_count == 2  # type: ignore[attr-defined]
    budget = parsed.pages[0][1]  # type: ignore[attr-defined]
    assert budget.startswith("# Budget")
    assert "- Platform | 12000 | Reviewed every quarter" in budget
    assert "- Data | 8000" in budget
    assert "\n\n\n" not in budget


def test_html_keeps_text_and_headings_but_drops_scripts_and_styles(tmp_path: Path) -> None:
    ((_, text),) = read(tmp_path, files.html_bytes(), d.HTML).pages  # type: ignore[attr-defined]
    assert "# Handbook" in text and "# Remote work" in text
    assert "two days a week" in text and "- Use the company VPN" in text and "Monday | Yes" in text
    assert "secret" not in text and "color:red" not in text


def test_markdown_and_text_pass_through(tmp_path: Path) -> None:
    ((_, md),) = read(tmp_path, files.markdown_bytes(), d.MARKDOWN).pages  # type: ignore[attr-defined]
    assert md.startswith("# Policies")
    ((_, txt),) = read(tmp_path, b"\xef\xbb\xbfplain text with a BOM", d.TEXT).pages  # type: ignore[attr-defined]
    assert txt == "plain text with a BOM"


def test_corrupt_office_files_are_refused(tmp_path: Path) -> None:
    for kind in (d.DOCX, d.PPTX, d.XLSX):
        with pytest.raises(ParseError, match="damaged"):
            read(tmp_path, b"PK\x03\x04 not really a document", kind)


def test_every_reader_output_chunks_into_passages(tmp_path: Path) -> None:
    for name, make in files.ALL_TYPES.items():
        kind = d.detect(make(), name).kind
        parsed = read(tmp_path, make(), kind)
        assert chunk_pages(parsed.pages, size=128, overlap=16), name  # type: ignore[attr-defined]


def test_a_slow_parse_is_stopped_at_the_time_limit(tmp_path: Path) -> None:
    path = tmp_path / "upload"
    path.write_bytes(files.pdf_bytes())
    with pytest.raises(ParseError, match="took longer") as e:
        parse_in_sandbox(path, d.PDF, max_pages=1000, timeout_seconds=0)
    assert e.value.code == "timeout"


def test_the_parser_cannot_open_a_network_connection() -> None:
    code = (
        "from core.parsing.runner import lock_down\n"
        "lock_down(1024, 60)\n"
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('127.0.0.1', 9))\n"
        "except OSError as e:\n"
        "    print('blocked:', e)\n"
        "else:\n"
        "    print('connected')\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.startswith("blocked:")


def test_the_parser_does_not_inherit_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-value")
    seen = {}
    real_run = subprocess.run

    def spy(cmd, **kwargs):  # type: ignore[no-untyped-def]
        seen.update(kwargs["env"])
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    read(tmp_path, b"hello", d.TEXT)
    assert "GEMINI_API_KEY" not in seen and "DATABASE_URL" not in seen
