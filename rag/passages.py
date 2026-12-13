"""Work out which parts of a passage are not new, for the document page to show them muted.

Passages overlap by a few sentences so an idea cut at a boundary is still whole in one of them, and
pages often start with the same running header. Neither is content the reader needs to read twice.
"""

import math
import re
from collections.abc import Sequence

MIN_OVERLAP_CHARS = 20
MAX_OVERLAP_CHARS = 800
_WORD = re.compile(r"\S+")


def overlap_length(previous: str, current: str) -> int:
    """How many characters at the start of `current` repeat the end of `previous` (0 if fewer than 20)."""
    longest = min(len(previous), len(current), MAX_OVERLAP_CHARS)
    for n in range(longest, MIN_OVERLAP_CHARS - 1, -1):
        if previous.endswith(current[:n]) and (n == len(current) or current[n].isspace() or current[n - 1].isspace()):
            return n
    return 0


def running_header_length(first_passage_of_each_page: Sequence[str]) -> int:
    """Characters of a header that starts at least half the pages (and at least three), or 0.

    Takes the text of the first passage on every page. The header is the longest run of leading words
    (two or more) that enough pages share.
    """
    pages = len(first_passage_of_each_page)
    need = max(3, math.ceil(pages / 2))
    if pages < need:
        return 0
    words = [[m.group() for m in _WORD.finditer(t)] for t in first_passage_of_each_page]
    for n in range(12, 1, -1):
        counts: dict[tuple[str, ...], int] = {}
        for w in words:
            if len(w) > n:
                counts[tuple(w[:n])] = counts.get(tuple(w[:n]), 0) + 1
        winners = [k for k, c in counts.items() if c >= need]
        if winners:
            return len(" ".join(winners[0]))
    return 0
