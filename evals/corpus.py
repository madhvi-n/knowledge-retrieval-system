"""The seeded test corpus: a small fictional company's documents in three collections.

Text files are committed under evals/corpus/. The Word, Excel and scanned-PDF files are built here so
the repository holds no opaque binaries (the sample PDF aside). The scanned PDF has blank pages; its
text comes from a sidecar `.ocr.json`, standing in for text recognition.
"""

import io
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
from docx import Document
from pypdf import PdfWriter

from core.parsing import detect
from core.parsing.readers import Parsed, parse

ROOT = Path(__file__).parent / "corpus"
COLLECTIONS = {"hr": "HR", "eng": "Engineering", "finance": "Finance"}


@dataclass
class CorpusDoc:
    collection: str
    name: str
    path: Path
    ocr: dict[int, str] = field(default_factory=dict)  # page -> recognised text, for scanned files


def _benefits() -> bytes:
    doc = Document()
    doc.add_heading("Benefits", level=1)
    doc.add_paragraph(
        "Northwind offers the following benefits to every full-time employee from the first day of employment."
    )
    doc.add_heading("Health plans", level=2)
    table = doc.add_table(rows=3, cols=3)
    rows = [
        ("Plan", "Monthly premium", "Who is covered"),
        ("Health Silver", "120 dollars", "The employee only"),
        ("Health Gold", "310 dollars", "The employee and their family"),
    ]
    for r, values in enumerate(rows):
        for c, value in enumerate(values):
            table.rows[r].cells[c].text = value
    doc.add_heading("Pension and wellbeing", level=2)
    doc.add_paragraph(
        "The company matches pension contributions up to four percent of salary. A gym stipend of thirty dollars a month is paid to anyone who submits a membership receipt. Each employee also has a learning budget of fifteen hundred dollars a year for courses and books."
    )
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _budget() -> bytes:
    book = openpyxl.Workbook()
    cloud = book.active
    cloud.title = "Cloud spend"
    for row in [("Team", "Q1", "Q2"), ("Platform", 120000, 135000), ("Data", 85000, 92000), ("Security", 30000, 31000)]:
        cloud.append(row)
    heads = book.create_sheet("Headcount")
    for row in [("Team", "Open roles", "Filled"), ("Platform", 3, 14), ("Data", 2, 9), ("Security", 1, 5)]:
        heads.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _scan() -> bytes:
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=300, height=400)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


OCR_TEXT = {
    "q3-memo.pdf": {
        1: "Q3 finance memo. Headcount is frozen until the end of March. The budget reforecast is due on the fourteenth of October and must be sent to the finance business partner.",
        2: "Capital purchases above one hundred thousand dollars need approval from the board. The travel budget for the fourth quarter is cut by ten percent.",
    }
}
BUILT = {("hr", "benefits.docx"): _benefits, ("finance", "budget.xlsx"): _budget, ("finance", "q3-memo.pdf"): _scan}


def build(dest: Path) -> list[CorpusDoc]:
    """Copy the committed files and build the rest into `dest`. Returns every document."""
    docs: list[CorpusDoc] = []
    for collection in COLLECTIONS:
        (dest / collection).mkdir(parents=True, exist_ok=True)
        for source in sorted((ROOT / collection).iterdir()):
            shutil.copy(source, dest / collection / source.name)
            docs.append(CorpusDoc(collection, source.name, dest / collection / source.name))
    for (collection, name), make in BUILT.items():
        path = dest / collection / name
        path.write_bytes(make())
        docs.append(CorpusDoc(collection, name, path, OCR_TEXT.get(name, {})))
    return sorted(docs, key=lambda d: (d.collection, d.name))


def read(doc: CorpusDoc) -> Parsed:
    """The document's pages, with recognised text filled in for blank scanned pages."""
    data = doc.path.read_bytes()
    parsed = parse(doc.path, detect.detect(data, doc.name).kind, 1000)
    if doc.ocr:
        pages = dict(parsed.pages)
        for number in parsed.blank_pages:
            pages[number] = doc.ocr.get(number, "")
        parsed = Parsed(sorted(pages.items(), key=lambda p: p[0] or 0), parsed.page_count, [])
    return parsed


def load_golden(path: Path | None = None) -> list[dict]:  # type: ignore[type-arg]
    path = path or Path(__file__).parent / "golden.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
