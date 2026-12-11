import io
import zipfile

import pytest

from core.parsing import detect as d
from core.parsing.errors import UnsupportedFile
from tests import files


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("guide.pdf", d.PDF),
        ("policy.docx", d.DOCX),
        ("deck.pptx", d.PPTX),
        ("budget.xlsx", d.XLSX),
        ("handbook.html", d.HTML),
        ("policies.md", d.MARKDOWN),
        ("notes.txt", d.TEXT),
    ],
)
def test_each_supported_type_is_recognised(name: str, kind: str) -> None:
    found = d.detect(files.ALL_TYPES[name](), name)
    assert found.kind == kind
    assert found.mime == d.MIME[kind]


def test_content_wins_over_the_extension() -> None:
    assert d.detect(files.docx_bytes(), "report.pdf").kind == d.DOCX
    assert d.detect(files.pdf_bytes(), "notes.txt").kind == d.PDF
    assert d.detect(files.xlsx_bytes(), "data.docx").kind == d.XLSX


def test_html_is_found_by_its_content_even_with_a_txt_name() -> None:
    assert d.detect(files.html_bytes(), "page.txt").kind == d.HTML


@pytest.mark.parametrize(
    "data",
    [b"", b"MZ\x90\x00\x03\x00\x00\x00" + bytes(range(256)) * 4, b"\x7fELF" + b"\x00" * 100, bytes(range(256)) * 8],
)
def test_binaries_and_empty_files_are_refused(data: bytes) -> None:
    with pytest.raises(UnsupportedFile):
        d.detect(data, "notes.txt")


def test_old_office_files_get_a_helpful_message() -> None:
    with pytest.raises(UnsupportedFile, match=r"\.docx"):
        d.detect(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600, "old.doc")


def test_a_zip_that_is_not_a_document_is_refused() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(UnsupportedFile, match="isn't a supported document"):
        d.detect(buf.getvalue(), "archive.docx")


def test_a_broken_zip_is_refused() -> None:
    with pytest.raises(UnsupportedFile, match="damaged"):
        d.detect(b"PK\x03\x04" + b"garbage" * 50, "x.docx")


def test_a_zip_bomb_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "_ZIP_MAX_UNPACKED", 1000)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "a" * 100_000)
    with pytest.raises(UnsupportedFile, match="larger once unpacked"):
        d.detect(buf.getvalue(), "bomb.docx")


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\report.pdf", "report.pdf"),
        ("a/b/c.txt", "c.txt"),
        ("..hidden.txt", "hidden.txt"),
        ("bad<>name?.pdf", "bad name .pdf"),
        ("tab\tand\nnewline.txt", "tab and newline.txt"),
        ("", "document"),
        ("///", "document"),
    ],
)
def test_filenames_are_cleaned(raw: str, clean: str) -> None:
    assert d.clean_filename(raw) == clean


def test_long_filenames_keep_their_extension() -> None:
    name = d.clean_filename("x" * 400 + ".pdf")
    assert len(name) == 200 and name.endswith(".pdf")
