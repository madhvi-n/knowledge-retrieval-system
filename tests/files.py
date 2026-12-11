"""Small real files of every supported type, built in memory for tests."""

import io

import openpyxl
from docx import Document
from pptx import Presentation
from pypdf import PdfReader, PdfWriter

FIXTURE_PDF = "tests/fixtures/AI_QnA_Guide_Extended.pdf"

LEAVE = "Employees receive twenty five days of annual leave each calendar year, and unused days carry over."
EXPENSES = "Expense reports must be filed within thirty days of the purchase together with every receipt."


def pdf_bytes() -> bytes:
    with open(FIXTURE_PDF, "rb") as f:
        return f.read()


def blank_pdf(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=300, height=300)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def mixed_pdf() -> bytes:
    """Page 1 has text, page 2 is blank (as a scan would look)."""
    writer = PdfWriter()
    writer.add_page(PdfReader(FIXTURE_PDF).pages[0])
    writer.add_blank_page(width=300, height=300)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def encrypted_pdf() -> bytes:
    writer = PdfWriter()
    writer.append(PdfReader(FIXTURE_PDF))
    writer.encrypt("secret")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx_bytes() -> bytes:
    doc = Document()
    doc.add_heading("Leave policy", level=1)
    doc.add_paragraph(LEAVE)
    doc.add_heading("Expenses", level=2)
    doc.add_paragraph(EXPENSES)
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Item", "Limit"
    table.rows[1].cells[0].text, table.rows[1].cells[1].text = "Hotel", "two hundred dollars a night"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def pptx_bytes() -> bytes:
    deck = Presentation()
    for title, body in (("Roadmap", "The mobile app launches in the third quarter of the year."), ("Risks", EXPENSES)):
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    deck.slides[0].notes_slide.notes_text_frame.text = "Mention the pilot customers during the roadmap talk."
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def xlsx_bytes() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.append(["Team", "Cloud spend", "Notes"])
    sheet.append(["Platform", 12000, "Reviewed every quarter by the finance partner"])
    sheet.append([None, None, None])
    sheet.append(["Data", 8000, "Includes the training cluster and storage costs"])
    second = book.create_sheet("Headcount")
    second.append(["Team", "People"])
    second.append(["Platform", 14])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def html_bytes() -> bytes:
    return (
        b"<!doctype html><html><head><title>Handbook</title><style>p{color:red}</style></head><body>"
        b"<script>var secret = 'do not index';</script><h1>Remote work</h1>"
        b"<p>Staff may work from home two days a week with manager approval.</p>"
        b"<ul><li>Use the company VPN at all times</li></ul>"
        b"<table><tr><th>Day</th><th>Allowed</th></tr><tr><td>Monday</td><td>Yes</td></tr></table>"
        b"</body></html>"
    )


def markdown_bytes() -> bytes:
    return f"# Policies\n\n## Leave\n\n{LEAVE}\n\n## Expenses\n\n{EXPENSES}\n".encode()


def text_bytes() -> bytes:
    return f"{LEAVE} {EXPENSES}\n".encode()


# name -> (bytes factory, expected mime kind); one of each supported type
ALL_TYPES = {
    "guide.pdf": pdf_bytes,
    "policy.docx": docx_bytes,
    "deck.pptx": pptx_bytes,
    "budget.xlsx": xlsx_bytes,
    "handbook.html": html_bytes,
    "policies.md": markdown_bytes,
    "notes.txt": text_bytes,
}
