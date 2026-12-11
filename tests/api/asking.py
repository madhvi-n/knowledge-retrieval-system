"""Helpers for asking questions in tests."""

import json
import time
from collections.abc import Callable, Iterator
from typing import Any

from core.providers.fake import FakeProvider
from tests.api.conftest import Actor


class Chat(FakeProvider):
    """The offline provider with a scriptable answer: records every prompt, can fail or be slow."""

    name = "fake"

    def __init__(self, name: str = "fake", *, answer: str | None = None):
        self.name = name
        self.answer, self.prompts, self.systems, self.delay = answer, [], [], 0.0
        self.error: Exception | None = None
        self.error_after: str | None = None  # emit this text, then fail

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        self.prompts.append(prompt)
        self.systems.append(system)
        if self.delay:
            time.sleep(self.delay)
        if self.error_after is not None:
            yield self.error_after
        if self.error:
            raise self.error
        if self.answer is not None:
            yield from (self.answer[i : i + 12] for i in range(0, len(self.answer), 12))
        else:
            yield from super().stream_chat(system=system, prompt=prompt, model=model, max_tokens=max_tokens)


def events(response: Any) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line]


def ask(actor: Actor, question: str, **body: Any) -> list[dict[str, Any]]:
    return events(actor.post("/ask", json={"question": question, **body}))


def kinds(evs: list[dict[str, Any]]) -> list[str]:
    return [e["event"] for e in evs]


def of(evs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e for e in evs if e["event"] == kind]


def text_of(evs: list[dict[str, Any]]) -> str:
    return "".join(e["text"] for e in of(evs, "delta"))


def on_call(fn: Callable[[], Any]) -> Callable[[], Any]:
    return fn
