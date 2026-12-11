"""One reader per file type. Each returns (page number, text) pairs for the chunker.

Pages are PDF pages, slides and sheets; Word, HTML, Markdown and text files have no pages.
Headings come out as Markdown `#` lines and table rows and list items as `- ` lines, which
is what core.chunking splits on. These readers run inside the sandbox (see sandbox.py).
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from core.parsing import detect
from core.parsing.errors import ParseError

# Fewer visible characters than this on a PDF page means it has no text layer (a scan).
MIN_PAGE_CHARS = 5
MAX_SHEET_ROWS = 100_000


@dataclass
class Parsed:
    pages: list[tuple[int | None, str]]
    page_count: int | None  # None when the type has no pages
    blank_pages: list[int] = field(default_factory=list)  # PDF pages that need OCR


def _too_many(count: int, limit: int, noun: str) -> ParseError:
    return ParseError(f"This file has {count} {noun}; the limit is {limit}.", code="too_many_pages")


def _decode(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig", errors="replace")


def read_pdf(path: Path, max_pages: int) -> Parsed:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ParseError(
                "This PDF is password-protected. Remove the password and upload it again.", code="encrypted"
            )
        count = len(reader.pages)
        if count > max_pages:
            raise _too_many(count, max_pages, "pages")
        pages: list[tuple[int | None, str]] = []
        blank: list[int] = []
        for number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if len("".join(text.split())) < MIN_PAGE_CHARS:
                blank.append(number)
                text = ""
            pages.append((number, text))
    except ParseError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError):
        raise ParseError("This PDF couldn't be read. The file may be damaged.", code="corrupt") from None
    return Parsed(pages, count, blank)


def _row(cells: list[str]) -> str:
    cells = [" ".join(c.split()) for c in cells]
    return "- " + " | ".join(c for c in cells if c) if any(cells) else ""


def read_docx(path: Path, max_pages: int) -> Parsed:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(str(path))
        lines: list[str] = []
        for child in document.element.body.iterchildren():
            if child.tag.endswith("}p"):
                paragraph = Paragraph(child, document)
                text = paragraph.text.strip()
                if not text:
                    continue
                style = (paragraph.style.name if paragraph.style is not None else "") or ""
                if style == "Title":
                    lines.append(f"# {text}")
                elif m := re.match(r"Heading (\d)$", style):
                    lines.append(f"{'#' * min(int(m.group(1)), 6)} {text}")
                elif style.startswith("List"):
                    lines.append(f"- {text}")
                else:
                    lines.append(text)
            elif child.tag.endswith("}tbl"):
                for table_row in Table(child, document).rows:
                    if row := _row([cell.text for cell in table_row.cells]):
                        lines.append(row)
    except (KeyError, ValueError, OSError, AttributeError, TypeError):
        raise ParseError("This Word file couldn't be read. The file may be damaged.", code="corrupt") from None
    return Parsed([(None, "\n\n".join(lines))], None)


def read_pptx(path: Path, max_pages: int) -> Parsed:
    from pptx import Presentation

    try:
        deck = Presentation(str(path))
        count = len(deck.slides)
        if count > max_pages:
            raise _too_many(count, max_pages, "slides")
        pages: list[tuple[int | None, str]] = []
        for number, slide in enumerate(deck.slides, start=1):
            lines: list[str] = []
            title = slide.shapes.title
            if title is not None and title.has_text_frame and title.text_frame.text.strip():
                lines.append(f"# {title.text_frame.text.strip()}")
            for shape in slide.shapes:
                if shape.has_text_frame and shape is not title:
                    lines.extend(p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip())
                elif getattr(shape, "has_table", False) and shape.has_table:
                    for table_row in shape.table.rows:
                        if row := _row([cell.text for cell in table_row.cells]):
                            lines.append(row)
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    lines.append(f"Speaker notes: {notes}")
            pages.append((number, "\n\n".join(lines)))
    except ParseError:
        raise
    except (KeyError, ValueError, OSError, AttributeError, TypeError):
        raise ParseError("This PowerPoint file couldn't be read. The file may be damaged.", code="corrupt") from None
    return Parsed(pages, count)


def read_xlsx(path: Path, max_pages: int) -> Parsed:
    import openpyxl
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        # Opened as a file object because openpyxl refuses paths without an .xlsx extension.
        with path.open("rb") as handle:
            book = openpyxl.load_workbook(handle, read_only=True, data_only=True)
            if len(book.worksheets) > max_pages:
                raise _too_many(len(book.worksheets), max_pages, "sheets")
            pages: list[tuple[int | None, str]] = []
            for number, sheet in enumerate(book.worksheets, start=1):
                lines = [f"# {sheet.title}"]
                for index, values in enumerate(sheet.iter_rows(values_only=True)):
                    if index >= MAX_SHEET_ROWS:
                        raise ParseError(
                            f"The sheet “{sheet.title}” has more than {MAX_SHEET_ROWS:,} rows. "
                            "Split it and upload again.",
                            code="too_many_pages",
                        )
                    if row := _row(["" if v is None else str(v) for v in values]):
                        lines.append(row)
                pages.append((number, "\n\n".join(lines) if len(lines) > 1 else ""))
            book.close()
    except ParseError:
        raise
    except (InvalidFileException, KeyError, ValueError, OSError, AttributeError, TypeError):
        raise ParseError("This Excel file couldn't be read. The file may be damaged.", code="corrupt") from None
    return Parsed(pages, len(pages))


class _TextOf(HTMLParser):
    _SKIP = {"script", "style", "noscript", "template", "svg"}
    _BLOCK = {
        "p",
        "div",
        "section",
        "article",
        "tr",
        "br",
        "table",
        "ul",
        "ol",
        "blockquote",
        "pre",
        "header",
        "footer",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._buf: list[str] = []
        self._skip = 0
        self._prefix = ""
        self._title = False

    def _flush(self) -> None:
        text = " ".join("".join(self._buf).split())
        if text:
            self.lines.append(f"{self._prefix}{text}")
        self._buf.clear()
        self._prefix = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._title = True
        if tag in self._SKIP:
            self._skip += 1
        if self._skip:
            return
        if m := re.fullmatch(r"h([1-6])", tag):
            self._flush()
            self._prefix = "#" * int(m.group(1)) + " "
        elif tag == "li":
            self._flush()
            self._prefix = "- "
        elif tag in self._BLOCK:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._title = False
            self._flush()
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in {"td", "th"} and not self._skip:
            self._buf.append(" | ")
        elif not self._skip:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._title:
            if not self.lines:
                self._buf.append(data)
                self._prefix = "# "
            return
        if not self._skip:
            self._buf.append(data)


def read_html(path: Path, max_pages: int) -> Parsed:
    parser = _TextOf()
    try:
        parser.feed(_decode(path))
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        raise ParseError("This HTML file couldn't be read.", code="corrupt") from None
    parser._flush()
    return Parsed([(None, "\n\n".join(parser.lines))], None)


def read_text(path: Path, max_pages: int) -> Parsed:
    return Parsed([(None, _decode(path))], None)


READERS = {
    detect.PDF: read_pdf,
    detect.DOCX: read_docx,
    detect.PPTX: read_pptx,
    detect.XLSX: read_xlsx,
    detect.HTML: read_html,
    detect.MARKDOWN: read_text,
    detect.TEXT: read_text,
}


def parse(path: Path | str, kind: str, max_pages: int) -> Parsed:
    return READERS[kind](Path(path), max_pages)
