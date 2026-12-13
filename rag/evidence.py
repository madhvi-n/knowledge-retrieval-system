"""Find the sentence of a cited passage that supports what the answer says about it.

The match is by shared content words. It returns nothing unless the match is good enough to be
honest: a highlight that points at the wrong sentence is worse than none.
"""

import re

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[a-z0-9]+")
_CITE = re.compile(r"\[\d+\]")
_STOP = frozenset(
    "the a an and or of to in on for with by is are was were be been it its this that these those as at from "
    "not but if then than so such can may will would should could has have had do does did into about over".split()
)
MIN_SHARED = 3  # content words the two sentences must share
MIN_OVERLAP = 0.5  # of the shorter sentence's content words


def _content(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in _STOP}


def supporting_sentence(passage: str, answer: str, n: int) -> str | None:
    """The sentence of `passage` that best backs the parts of `answer` that cite `[n]`, or None."""
    claims = [_content(_CITE.sub(" ", s)) for s in _SENTENCE.split(answer) if f"[{n}]" in s]
    claims = [c for c in claims if c]
    if not claims:
        return None
    best, best_score = None, 0.0
    for sentence in (s.strip() for s in _SENTENCE.split(passage)):
        words = _content(sentence)
        if not words:
            continue
        for claim in claims:
            shared = len(words & claim)
            score = shared / min(len(words), len(claim))
            if shared >= MIN_SHARED and score >= MIN_OVERLAP and score > best_score:
                best, best_score = sentence, score
    return best
