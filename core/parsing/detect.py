"""Work out what a file is from its bytes. The extension only chooses between text flavours."""

import io
import os
import re
import unicodedata
import zipfile
from dataclasses import dataclass

from core.parsing.errors import UnsupportedFile

PDF = "pdf"
DOCX = "docx"
PPTX = "pptx"
XLSX = "xlsx"
HTML = "html"
MARKDOWN = "markdown"
TEXT = "text"

MIME = {
    PDF: "application/pdf",
    DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    PPTX: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    HTML: "text/html",
    MARKDOWN: "text/markdown",
    TEXT: "text/plain",
}
KIND_OF_MIME = {mime: kind for kind, mime in MIME.items()}

SUPPORTED_TEXT = "PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx), HTML, Markdown and plain text"

_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old .doc, .xls and .ppt files
_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
_ZIP_MAX_ENTRIES = 10_000
_ZIP_MAX_UNPACKED = 500 * 1024 * 1024
_ZIP_MARKERS = {"word/document.xml": DOCX, "ppt/presentation.xml": PPTX, "xl/workbook.xml": XLSX}
_HTML_START = re.compile(r"^\s*(<!doctype\s+html|<html[\s>])", re.I)


@dataclass(frozen=True)
class Detected:
    kind: str
    mime: str


def _office_kind(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = z.infolist()
            if len(entries) > _ZIP_MAX_ENTRIES or sum(e.file_size for e in entries) > _ZIP_MAX_UNPACKED:
                raise UnsupportedFile("This file is far larger once unpacked than it looks, so it was not accepted.")
            names = set(z.namelist())
    except zipfile.BadZipFile:
        raise UnsupportedFile("This file looks damaged and couldn't be opened.") from None
    for marker, kind in _ZIP_MARKERS.items():
        if marker in names:
            return kind
    raise UnsupportedFile(f"This archive isn't a supported document. Supported files: {SUPPORTED_TEXT}.")


def _looks_like_text(data: bytes) -> bool:
    sample = data[:8192]
    if b"\x00" in sample:
        return False
    controls = sum(1 for b in sample if b < 32 and b not in (9, 10, 12, 13))
    return controls <= max(1, len(sample) // 100)


def detect(data: bytes, filename: str) -> Detected:
    """Raises UnsupportedFile with a plain-English reason when the file can't be used."""
    if not data:
        raise UnsupportedFile("This file is empty.")
    if b"%PDF-" in data[:1024]:
        kind = PDF
    elif data.startswith(_OLE):
        raise UnsupportedFile(
            "Old Office files (.doc, .xls, .ppt) aren't supported. "
            "Save the file as .docx, .xlsx or .pptx and upload it again."
        )
    elif data.startswith(_ZIP_MAGIC):
        kind = _office_kind(data)
    elif _looks_like_text(data):
        extension = os.path.splitext(filename)[1].lower()
        head = data[:1024].decode("utf-8", errors="ignore").lstrip("﻿")
        if extension in {".html", ".htm"} or _HTML_START.match(head):
            kind = HTML
        elif extension in {".md", ".markdown"}:
            kind = MARKDOWN
        else:
            kind = TEXT
    else:
        raise UnsupportedFile(f"This type of file isn't supported. Supported files: {SUPPORTED_TEXT}.")
    return Detected(kind, MIME[kind])


_BAD_NAME_CHARS = re.compile(r'[<>:"|?*\x00-\x1f\x7f]')


def clean_filename(name: str, *, limit: int = 200) -> str:
    """A safe display name: no folders, no control characters, bounded length. Never used as a path."""
    name = unicodedata.normalize("NFKC", name).replace("\\", "/").rsplit("/", 1)[-1]
    name = " ".join(_BAD_NAME_CHARS.sub(" ", name).split()).lstrip(".").strip()
    if len(name) > limit:
        stem, ext = os.path.splitext(name)
        name = stem[: limit - len(ext)] + ext
    return name or "document"
