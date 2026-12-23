"""Judges score an answer against its passages and a reference answer.

`HeuristicJudge` uses word overlap: free, offline and deterministic, so the harness and the pull-request
gate run without keys. It is a stand-in, not a model's opinion. `ModelJudge` asks a model with the
versioned prompts in evals/judges/ and reads back JSON.
"""

import json
import re
import secrets
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rag.answer import _defence
from rag.evidence import _content
from rag.providers.base import ModelProvider

PROMPTS = Path(__file__).parent / "judges"
# A judge model that is busy (503, rate limits) is asked again after these waits, in seconds. If it still fails, that
# one check is recorded as a judge error and the run carries on, instead of losing every answer scored so far.
RETRY_WAITS = (15.0, 45.0)
_CITE = re.compile(r"\[(\d+)\]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


class JudgeError(Exception):
    """The judge's reply could not be used."""


@dataclass
class Verdict:
    score: float | None  # None when there was nothing to judge or the judge failed
    reasoning: str = ""
    details: list[dict[str, Any]] = field(default_factory=list)


def sentences(answer: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(answer) if len(s.split()) >= 3]


def claims_with_citations(answer: str) -> list[tuple[str, list[int]]]:
    """(sentence without its markers, the passage numbers it cites)."""
    return [(_CITE.sub("", s).strip(), [int(n) for n in _CITE.findall(s)]) for s in sentences(answer)]


def prompt_version(name: str) -> str:
    return sorted(p.stem for p in PROMPTS.glob(f"{name}.v*.md"))[-1].split(".")[-1]


class Judge(ABC):
    name: str

    @abstractmethod
    def faithfulness(self, answer: str, passages: list[str]) -> Verdict: ...

    @abstractmethod
    def citation_precision(self, answer: str, passages: list[str]) -> Verdict: ...

    @abstractmethod
    def correctness(self, question: str, reference: str, answer: str) -> Verdict: ...

    def versions(self) -> dict[str, str]:
        return {n: prompt_version(n) for n in ("faithfulness", "citation", "correctness")}


def _overlap(claim: str, passage: str) -> tuple[int, float]:
    """(shared content words, share of the claim's content words that the passage has)."""
    words, theirs = _content(claim), _content(passage)
    if not words:
        return 0, 0.0
    shared = len(words & theirs)
    return shared, shared / len(words)


class HeuristicJudge(Judge):
    name = "heuristic"

    def faithfulness(self, answer: str, passages: list[str]) -> Verdict:
        claims = [c for c, _ in claims_with_citations(answer)]
        if not claims:
            return Verdict(None, "no claims")
        details = []
        for claim in claims:
            best = max((_overlap(claim, p) for p in passages), default=(0, 0.0), key=lambda x: x[1])
            details.append({"claim": claim, "supported": best[1] >= 0.6 and best[0] >= 3})
        ok = sum(bool(d["supported"]) for d in details)
        return Verdict(
            ok / len(details), f"{ok} of {len(details)} claims share most of their words with a passage", details
        )

    def citation_precision(self, answer: str, passages: list[str]) -> Verdict:
        details = []
        for claim, numbers in claims_with_citations(answer):
            for n in numbers:
                shared, share = _overlap(claim, passages[n - 1]) if 1 <= n <= len(passages) else (0, 0.0)
                details.append({"n": n, "claim": claim, "supported": shared >= 3 and share >= 0.5})
        if not details:
            return Verdict(None, "no citations")
        ok = sum(bool(d["supported"]) for d in details)
        return Verdict(
            ok / len(details), f"{ok} of {len(details)} citations point at a passage with the same words", details
        )

    def correctness(self, question: str, reference: str, answer: str) -> Verdict:
        wanted = _content(reference)
        if not wanted:
            return Verdict(None, "empty reference")
        recall = len(wanted & _content(answer)) / len(wanted)
        return Verdict(1 + round(4 * recall), f"{recall:.0%} of the reference's words appear in the answer")


class ModelJudge(Judge):
    def __init__(self, provider: ModelProvider, model: str):
        self.provider, self.model, self.name = provider, model, model

    def _ask(self, prompt_name: str, sections: dict[str, str]) -> dict[str, Any]:
        system = (PROMPTS / f"{prompt_name}.{prompt_version(prompt_name)}.md").read_text(encoding="utf-8")
        nonce = secrets.token_hex(4)
        parts = []
        for label, body in sections.items():
            fence_open, fence_close = f"<<<{label}-{nonce}", f"{label}-{nonce}>>>"
            parts.append(f"{fence_open}\n{_defence(_defence(body, fence_open), fence_close)}\n{fence_close}")
        prompt = "\n\n".join(parts)
        for wait in (*RETRY_WAITS, None):
            try:
                reply = "".join(
                    self.provider.stream_chat(system=system, prompt=prompt, model=self.model, max_tokens=1024)
                )
                break
            except Exception as e:  # the provider's own errors: overloaded, rate-limited, network
                if wait is None:
                    raise JudgeError(f"{self.model} did not answer: {type(e).__name__}: {e}") from e
                time.sleep(wait)
        return _json(reply)

    def faithfulness(self, answer: str, passages: list[str]) -> Verdict:
        data = self._ask("faithfulness", {"PASSAGE": _numbered(passages), "ANSWER": _strip(answer)})
        claims = _list(data, "claims")
        if not claims:
            return Verdict(None, "no claims")
        ok = sum(bool(c.get("supported")) for c in claims)
        return Verdict(ok / len(claims), f"{ok} of {len(claims)} claims supported", claims)

    def citation_precision(self, answer: str, passages: list[str]) -> Verdict:
        if not _CITE.search(answer):
            return Verdict(None, "no citations")
        data = self._ask("citation", {"PASSAGE": _numbered(passages), "ANSWER": answer})
        cites = _list(data, "citations")
        if not cites:
            return Verdict(None, "no citations")
        ok = sum(bool(c.get("supported")) for c in cites)
        return Verdict(ok / len(cites), f"{ok} of {len(cites)} citations supported", cites)

    def correctness(self, question: str, reference: str, answer: str) -> Verdict:
        data = self._ask("correctness", {"QUESTION": question, "REFERENCE": reference, "ANSWER": _strip(answer)})
        score = data.get("score")
        if not isinstance(score, int | float) or not 1 <= score <= 5:
            raise JudgeError("the score was not a number from 1 to 5")
        return Verdict(float(score), str(data.get("reason", "")))


def _numbered(passages: list[str]) -> str:
    return "\n\n".join(f"[{n}] {p}" for n, p in enumerate(passages, start=1))


def _strip(answer: str) -> str:
    return _CITE.sub("", answer)


def _list(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key)
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise JudgeError(f"the reply had no usable {key!r} list")
    return value


def _json(reply: str) -> dict[str, Any]:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end < start:
        raise JudgeError("the reply was not JSON")
    try:
        data = json.loads(reply[start : end + 1])
    except ValueError:
        raise JudgeError("the reply was not valid JSON") from None
    if not isinstance(data, dict):
        raise JudgeError("the reply was not a JSON object")
    return data
