"""API tests run against a real Postgres (TEST_DATABASE_URL) with a controllable clock."""

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from api.config import Settings
from api.index import StaticIndex
from api.main import create_app
from api.models import ModelHub
from api.ratelimit import MemoryRateLimiter
from api.security import hash_password
from core.files import LocalFileStore
from db.models import (
    Base,
    Chunk,
    Collection,
    CollectionAccess,
    Document,
    DocumentVersion,
    Team,
    TeamMember,
    User,
)
from db.queue import PostgresJobQueue
from rag.providers.fake import FakeProvider
from rag.search.local import LocalBackend
from rag.settings import RetrievalSettings
from worker.ingest import Ingestor

PASSWORD = "correct horse battery staple"
ORIGIN = "https://testserver"
START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


@dataclass
class Person:
    id: uuid.UUID
    email: str
    password: str = PASSWORD


class Actor:
    """A browser: a cookie jar plus the CSRF token it was given at sign-in."""

    def __init__(self, client: TestClient, csrf: str | None = None):
        self.client, self.csrf = client, csrf

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        if self.csrf and "X-CSRF-Token" not in headers:
            headers["X-CSRF-Token"] = self.csrf
        return self.client.request(method, f"/api{url}", headers=headers, **kwargs)

    def get(self, url: str, **kw: Any) -> Any:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw: Any) -> Any:
        return self.request("POST", url, **kw)

    def put(self, url: str, **kw: Any) -> Any:
        return self.request("PUT", url, **kw)

    def patch(self, url: str, **kw: Any) -> Any:
        return self.request("PATCH", url, **kw)

    def delete(self, url: str, **kw: Any) -> Any:
        return self.request("DELETE", url, **kw)


def _ensure_schema(url: str) -> None:
    engine = create_engine(url)
    inspector = inspect(engine)
    cols = {c["name"] for c in inspector.get_columns("collections")} if inspector.has_table("collections") else set()
    with engine.connect() as c:
        has_truncate_guard = c.execute(text("SELECT 1 FROM pg_trigger WHERE tgname = 'audit_log_no_truncate'")).first()
    if "monthly_budget_usd" not in cols or not has_truncate_guard:  # an older schema is rebuilt from the migrations
        with engine.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], check=True, env={**os.environ, "DATABASE_URL": url}
        )
    with engine.begin() as c:
        names = ", ".join(t.name for t in Base.metadata.sorted_tables)
        # The audit log refuses TRUNCATE on purpose; a test database is the one place it is switched off.
        c.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_truncate"))
        c.execute(text(f"TRUNCATE {names} CASCADE"))
        c.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_truncate"))
    engine.dispose()


EMBED_DIM = 256


class World:
    def __init__(self, url: str, files_dir: Path, **overrides: Any):
        self.clock = Clock()
        self.settings = Settings(
            database_url=url, app_env="test", argon2_memory_kib=1024, argon2_time_cost=1, **overrides
        )
        self.store = LocalFileStore(files_dir)
        self.provider = FakeProvider()
        self.backend = LocalBackend(EMBED_DIM)
        self.retrieval = RetrievalSettings(embedding_dim=EMBED_DIM, chunk_size=128, chunk_overlap=16)
        self.hub = ModelHub(self.settings, primary=self.provider)
        self.app = create_app(
            self.settings,
            limiter=MemoryRateLimiter(lambda: self.clock.now.timestamp()),
            clock=self.clock,
            file_store=self.store,
            index=StaticIndex(self.backend),
            models=self.hub,
            retrieval=self.retrieval,
        )
        self.clients: list[TestClient] = []
        self.ocr: Any = None
        self.sleeps: list[float] = []

    def ingestor(self) -> Ingestor:
        """A worker wired to this world's database, file store and an in-memory search index."""
        return Ingestor(
            sessions=self.app.state.sessionmaker,
            queue=PostgresJobQueue(self.app.state.sessionmaker, self.clock),
            store=self.store,
            backend=self.backend,
            provider=self.provider,
            retrieval=self.retrieval,
            config=self.settings,
            ocr=self.ocr,
            sleep=self.sleeps.append,
            clock=self.clock,
        )

    def set_retrieval(self, **changes: Any) -> None:
        """Change retrieval settings for this world, both for the worker and for asking."""
        self.retrieval = self.retrieval.model_copy(update=changes)
        self.app.state.settings_store.set_fixed(self.retrieval)

    def use_fallback(self, provider: Any, model: str = "backup-model", first_token_seconds: float = 5.0) -> None:
        self.hub._secondary = provider
        self.settings.fallback_model = model
        self.settings.first_token_seconds = first_token_seconds

    def work(self, limit: int = 50) -> int:
        """Run the worker until nothing is due; returns how many jobs it took."""
        worker, taken = self.ingestor(), 0
        while taken < limit and worker.run_next():
            taken += 1
        return taken

    def db(self) -> Any:
        return self.app.state.sessionmaker()

    def browser(self) -> Actor:
        client = TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        self.clients.append(client)
        return Actor(client)

    def login(self, who: Person, *, actor: Actor | None = None, code: str | None = None) -> Actor:
        actor = actor or self.browser()
        body: dict[str, Any] = {"email": who.email, "password": who.password}
        if code:
            body["code"] = code
        r = actor.post("/auth/login", json=body)
        assert r.status_code == 200, r.text
        actor.csrf = r.json()["csrf_token"]
        return actor

    # ------------------------------------------------------------- fixtures data

    def add_user(
        self,
        role: str = "reader",
        email: str | None = None,
        *,
        name: str = "Test Person",
        password: str = PASSWORD,
        must_change: bool = False,
        **extra: Any,
    ) -> Person:
        email = email or f"{role}-{uuid.uuid4().hex[:6]}@example.com"
        with self.db() as db:
            user = User(
                email=email,
                name=name,
                role=role,
                password_hash=hash_password(self.app.state.hasher, password),
                must_change_password=must_change,
                **extra,
            )
            db.add(user)
            db.commit()
            return Person(user.id, email, password)

    def add_collection(self, name: str) -> uuid.UUID:
        with self.db() as db:
            c = Collection(name=name)
            db.add(c)
            db.commit()
            return c.id

    def grant(
        self, collection: uuid.UUID, *, user: Person | None = None, team: uuid.UUID | None = None, level: str = "read"
    ) -> None:
        with self.db() as db:
            db.add(
                CollectionAccess(collection_id=collection, user_id=user.id if user else None, team_id=team, level=level)
            )
            db.commit()

    def add_team(self, name: str, *members: Person) -> uuid.UUID:
        with self.db() as db:
            t = Team(name=name)
            db.add(t)
            db.flush()
            db.add_all(TeamMember(team_id=t.id, user_id=m.id) for m in members)
            db.commit()
            return t.id

    def add_document(self, collection: uuid.UUID, name: str, *, passages: int = 3) -> uuid.UUID:
        with self.db() as db:
            doc = Document(collection_id=collection, name=name, status="ready")
            db.add(doc)
            db.flush()
            version = DocumentVersion(
                document_id=doc.id,
                file_key=f"k/{uuid.uuid4()}",
                sha256="0" * 64,
                size_bytes=10,
                mime_type="application/pdf",
                pages=2,
                chunks=passages,
            )
            db.add(version)
            db.flush()
            doc.current_version_id = version.id
            db.add_all(
                Chunk(document_version_id=version.id, ordinal=i, page=1, token_count=10, text_hash="0" * 64)
                for i in range(passages)
            )
            db.commit()
            return doc.id

    def audit_actions(self) -> list[str]:
        with self.db() as db:
            return [r[0] for r in db.execute(text("SELECT action FROM audit_log ORDER BY created_at, id"))]


@pytest.fixture
def make_world(database_url: str, tmp_path: Path) -> Iterator[Any]:
    _ensure_schema(database_url)
    worlds: list[World] = []

    def make(**overrides: Any) -> World:
        w = World(database_url, tmp_path / f"files-{len(worlds)}", **overrides)
        worlds.append(w)
        return w

    yield make
    for w in worlds:
        for c in w.clients:
            c.close()
        w.app.state.engine.dispose()


@pytest.fixture
def world(make_world: Any) -> World:
    w: World = make_world()
    return w


@pytest.fixture
def site(world: World) -> Any:
    from tests.api.site import Site

    return Site(world)
