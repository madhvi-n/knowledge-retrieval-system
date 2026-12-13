"""/api/health stays a cheap liveness answer; /api/health/ready asks the database and Redis."""

from typing import Any

from sqlalchemy.exc import OperationalError

from tests.api.conftest import World


class Redis:
    def __init__(self, error: Exception | None = None) -> None:
        self.error, self.pings = error, 0

    def ping(self) -> bool:
        self.pings += 1
        if self.error:
            raise self.error
        return True


def test_liveness_touches_neither_the_database_nor_redis(world: World) -> None:
    redis = Redis(ConnectionError("down"))
    world.app.state.redis = redis
    world.app.state.sessionmaker = _broken_sessionmaker
    r = world.browser().get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert redis.pings == 0


def test_ready_when_the_database_and_redis_answer(world: World) -> None:
    world.app.state.redis = Redis()
    r = world.browser().get("/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


def test_ready_without_redis_configured_counts_it_as_not_used(world: World) -> None:
    assert world.app.state.redis is None  # tests run without Redis
    r = world.browser().get("/health/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"database": "ok", "redis": "not used"}


def test_not_ready_when_redis_is_down_and_the_error_is_not_shown(world: World) -> None:
    world.app.state.redis = Redis(ConnectionError("redis://:hunter2@cache:6379 refused"))
    r = world.browser().get("/health/ready")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable", "checks": {"database": "ok", "redis": "failed"}}
    assert "hunter2" not in r.text


def test_not_ready_when_the_database_is_down(world: World) -> None:
    world.app.state.redis = Redis()
    world.app.state.sessionmaker = _broken_sessionmaker
    r = world.browser().get("/health/ready")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable", "checks": {"database": "failed", "redis": "ok"}}


def test_the_probe_works_from_any_host_name(make_world: Any) -> None:
    w: World = make_world(allowed_hosts="app.example.com")
    assert w.browser().get("/health/ready").status_code == 200  # the container is probed by its own address


class _Session:
    def __enter__(self) -> "_Session":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, *_: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))


def _broken_sessionmaker() -> _Session:
    return _Session()
