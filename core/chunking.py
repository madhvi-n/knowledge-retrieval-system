"""Split text into passages of at most `size` tokens.

Split on headings first, then paragraphs, then sentences, and pack sentences up to the
size. Tokens are counted with a simple word-and-punctuation tokenizer, so counts are close
to, but not identical with, any model's own tokenizer (see docs/decisions.md).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

MIN_TOKENS = 10  # shorter fragments are dropped, as in the prototype

_TOKEN = re.compile(r"\w+|[^\w\s]")
_MD_HEADING = re.compile(r"^(#{1,6})\s+(\S.*)$")
_NUM_HEADING = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+([A-Z].*)$")
_PARAGRAPH = re.compile(r"\n\s*\n")
# Sentence ends, plus line starts that open a new Q/A item or bullet.
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n(?=\s*(?:Q|A):\s)|\n(?=\s*[-*•]\s)")


def count_tokens(text: str) -> int:
    return len(_TOKEN.findall(text))


@dataclass(frozen=True)
class TextChunk:
    text: str
    token_count: int
    heading_path: str
    ordinal: int
    page: int | None = None


def _heading(line: str) -> tuple[int, str] | None:
    """(level, title) when the line looks like a heading."""
    line = line.strip()
    if m := _MD_HEADING.match(line):
        return len(m.group(1)), m.group(2).strip()
    if m := _NUM_HEADING.match(line):
        words = line.split()
        if len(words) <= 12 and not line.endswith((".", "?", "!", ":", ",", ";")):
            return m.group(1).count(".") + 1, line
    return None


def _sections(text: str, stack: list[tuple[int, str]]) -> list[tuple[str, str]]:
    """(heading path, body) pairs. `stack` carries open headings across calls (pages)."""
    out: list[tuple[str, str]] = []
    body: list[str] = []

    def path() -> str:
        return " > ".join(title for _, title in stack)

    def flush() -> None:
        if "".join(body).strip():
            out.append((path(), "\n".join(body)))
        body.clear()

    for line in text.splitlines():
        h = _heading(line)
        if h is None:
            body.append(line)
            continue
        flush()
        level, title = h
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        body.append(line)  # the heading stays in the text so its words are searchable
    flush()
    return out


def _units(body: str) -> list[str]:
    """Sentences, whitespace-normalised, from paragraphs of the body."""
    units: list[str] = []
    for paragraph in _PARAGRAPH.split(body):
        for sentence in _SENTENCE.split(paragraph):
            sentence = " ".join(sentence.split())
            if sentence:
                units.append(sentence)
    return units


def _tail(text: str, n: int) -> str:
    """The last n tokens of text, cut on a token boundary."""
    spans = [m.start() for m in _TOKEN.finditer(text)]
    return text[spans[-n] :] if len(spans) > n else text


def _hard_split(unit: str, size: int, overlap: int) -> list[str]:
    """Cut a sentence longer than `size` into token windows."""
    spans = [(m.start(), m.end()) for m in _TOKEN.finditer(unit)]
    step = size - overlap
    pieces = []
    for start in range(0, len(spans), step):
        window = spans[start : start + size]
        pieces.append(unit[window[0][0] : window[-1][1]])
        if start + size >= len(spans):
            break
    return pieces


def _pack(units: list[str], size: int, overlap: int) -> list[str]:
    counts = [count_tokens(u) for u in units]
    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    new_in_current = 0  # units in `current` that are not just carried-over overlap

    def carry_over() -> tuple[list[str], int]:
        if overlap <= 0 or not current:
            return [], 0
        kept: list[str] = []
        total = 0
        for unit in reversed(current):
            n = count_tokens(unit)
            if total + n > overlap:
                break
            kept.insert(0, unit)
            total += n
        if not kept:  # the last sentence alone is longer than the overlap
            piece = _tail(current[-1], overlap)
            return [piece], count_tokens(piece)
        return kept, total

    for unit, n in zip(units, counts, strict=True):
        if current and current_tokens + n > size:
            if new_in_current:
                chunks.append(" ".join(current))
            current, current_tokens = carry_over()
            new_in_current = 0
            if current_tokens + n > size:
                current, current_tokens = [], 0
        current.append(unit)
        current_tokens += n
        new_in_current += 1
    if current and new_in_current:
        chunks.append(" ".join(current))
    return chunks


def _chunk_body(body: str, size: int, overlap: int) -> list[str]:
    units: list[str] = []
    for unit in _units(body):
        if count_tokens(unit) > size:
            units.extend(_hard_split(unit, size, overlap))
        else:
            units.append(unit)
    return _pack(units, size, overlap)


def chunk_pages(pages: Sequence[tuple[int | None, str]], *, size: int = 512, overlap: int = 64) -> list[TextChunk]:
    """Chunk (page number, text) pairs. Headings stay open across page breaks."""
    if size < 1 or not 0 <= overlap < size:
        raise ValueError("size must be at least 1 and overlap in 0..size-1")
    stack: list[tuple[int, str]] = []
    chunks: list[TextChunk] = []
    for page, text in pages:
        for heading_path, body in _sections(text, stack):
            for piece in _chunk_body(body, size, overlap):
                tokens = count_tokens(piece)
                if tokens < MIN_TOKENS:
                    continue
                chunks.append(TextChunk(piece, tokens, heading_path, len(chunks), page))
    return chunks


def chunk_text(text: str, *, size: int = 512, overlap: int = 64) -> list[TextChunk]:
    return [replace(c, page=None) for c in chunk_pages([(None, text)], size=size, overlap=overlap)]
