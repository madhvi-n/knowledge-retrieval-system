"""The settings admins can change, kept in `settings_history` (the newest row is the current one).

Every change adds a row, so the history list and "revert" are the same data. Replicas read the
newest row at most a few seconds late.
"""

import time
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.answer import DEFAULT_SYSTEM_PROMPT
from core.settings import RetrievalSettings
from db.models import SettingsHistory

CACHE_SECONDS = 5.0
MAX_PROMPT_CHARS = 4000
# Changing these makes the stored passages and vectors out of date, so every document is processed again.
REINDEX_FIELDS = ("embedding_model", "embedding_dim", "chunk_size", "chunk_overlap")
EMBEDDING_MODELS = {
    "gemini": ["gemini-embedding-001"],
    "huggingface": ["BAAI/bge-small-en-v1.5", "BAAI/bge-base-en-v1.5", "sentence-transformers/all-MiniLM-L6-v2"],
}
ANSWER_MODELS = {
    "gemini": ["gemini-3.5-flash-lite", "gemini-3.8-flash"],
    "anthropic": ["claude-haiku-4-5-20251001", "claude-sonnet-5-5", "claude-opus-5-5"],
}
# Vector size each local model makes. Gemini's size is chosen by us, so it isn't listed.
FIXED_EMBEDDING_DIMS = {
    "BAAI/bge-small-en-v1.5": 384,
    "BAAI/bge-base-en-v1.5": 768,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
}


def default_retrieval(embedder: str, answerer: str) -> RetrievalSettings:
    """Settings for a fresh install: the models that belong to the chosen providers."""
    changes: dict[str, Any] = {}
    if embedder == "huggingface":
        # 0.64 is where evals/run.py found the best balance for bge-small: it declines unrelated questions
        # without declining real ones (see docs/decisions.md). Other models score on other scales.
        changes |= {
            "embedding_model": EMBEDDING_MODELS["huggingface"][0],
            "embedding_dim": 384,
            "relevance_threshold": 0.64,
        }
    if answerer == "anthropic":
        changes["answer_model"] = ANSWER_MODELS["anthropic"][0]
    return RetrievalSettings(**changes)


def answer_model_for(provider: str, stored: str) -> str:
    """The stored answer model if this provider offers it, otherwise the provider's first model.

    Switching ANSWER_PROVIDER should not leave answers pointing at another vendor's model name."""
    allowed = ANSWER_MODELS.get(provider)
    return stored if not allowed or stored in allowed else allowed[0]


class SettingsError(Exception):
    """The values are not allowed; the message is plain English."""


def to_row(retrieval: RetrievalSettings, system_prompt: str) -> dict[str, Any]:
    return {**retrieval.model_dump(), "system_prompt": system_prompt}


def from_row(row: dict[str, Any]) -> tuple[RetrievalSettings, str]:
    prompt = row.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
    known = {k: v for k, v in row.items() if k in RetrievalSettings.model_fields}
    return RetrievalSettings(**known), prompt


def validate(values: dict[str, Any], embedding_provider: str, answer_provider: str) -> tuple[RetrievalSettings, str]:
    """Check a full set of settings. Raises SettingsError with every problem in plain words."""
    try:
        retrieval, prompt = from_row(values)
    except ValidationError as e:
        problems = []
        for err in e.errors():
            field = ".".join(str(p) for p in err["loc"]) or "settings"
            problems.append(f"{field.replace('_', ' ')}: {err['msg'].removeprefix('Value error, ')}")
        raise SettingsError("; ".join(problems)) from None
    if len(prompt.strip()) == 0:
        raise SettingsError("The answer instructions can't be empty.")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise SettingsError(f"The answer instructions are longer than {MAX_PROMPT_CHARS:,} characters.")
    answers, embeddings = ANSWER_MODELS.get(answer_provider), EMBEDDING_MODELS.get(embedding_provider)
    if answers and retrieval.answer_model not in answers:
        raise SettingsError(f"Choose an answer model from the list: {', '.join(answers)}.")
    if embeddings and retrieval.embedding_model not in embeddings:
        raise SettingsError(f"Choose an embedding model from the list: {', '.join(embeddings)}.")
    fixed = FIXED_EMBEDDING_DIMS.get(retrieval.embedding_model)
    if embedding_provider == "huggingface" and fixed and retrieval.embedding_dim != fixed:
        raise SettingsError(
            f"{retrieval.embedding_model} makes vectors of size {fixed}, so set the embedding size to {fixed}."
        )
    return retrieval, prompt.strip()


def changed_fields(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    return [k for k in new if old.get(k) != new[k]]


class SettingsStore:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        fixed: RetrievalSettings | None = None,
        defaults: RetrievalSettings | None = None,
    ):
        self._sessions = sessions
        self._fixed = fixed
        self._defaults = defaults or RetrievalSettings()
        self._cached: tuple[float, RetrievalSettings, str] | None = None

    def set_fixed(self, retrieval: RetrievalSettings, prompt: str | None = None) -> None:
        """Use these settings and ignore the database (tests, or a deployment that pins them)."""
        self._fixed, self._fixed_prompt = retrieval, prompt or DEFAULT_SYSTEM_PROMPT

    _fixed_prompt: str = DEFAULT_SYSTEM_PROMPT

    def invalidate(self) -> None:
        self._cached = None

    def _load(self) -> tuple[RetrievalSettings, str]:
        if self._fixed is not None:
            return self._fixed, self._fixed_prompt
        now = time.monotonic()
        if self._cached and now - self._cached[0] < CACHE_SECONDS:
            return self._cached[1], self._cached[2]
        with self._sessions() as db:
            row = current_row(db)
        retrieval, prompt = from_row(row) if row else (self._defaults, DEFAULT_SYSTEM_PROMPT)
        self._cached = (now, retrieval, prompt)
        return retrieval, prompt

    @property
    def retrieval(self) -> RetrievalSettings:
        return self._load()[0]

    @property
    def system_prompt(self) -> str:
        return self._load()[1]


def current_row(db: Session) -> dict[str, Any] | None:
    found = db.scalars(
        select(SettingsHistory).order_by(SettingsHistory.changed_at.desc(), SettingsHistory.id.desc()).limit(1)
    ).first()
    return found.settings if found else None


def current(db: Session, defaults: RetrievalSettings | None = None) -> tuple[RetrievalSettings, str]:
    row = current_row(db)
    return from_row(row) if row else (defaults or RetrievalSettings(), DEFAULT_SYSTEM_PROMPT)
