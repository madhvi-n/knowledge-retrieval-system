import pytest
from fastapi.testclient import TestClient

from api.config import Settings
from api.main import create_app


def test_health_ok() -> None:
    client = TestClient(create_app())
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_docs_on_outside_production() -> None:
    assert TestClient(create_app()).get("/api/docs").status_code == 200


def test_production_refuses_dev_login() -> None:
    with pytest.raises(RuntimeError, match="DEV_LOGIN"):
        Settings(app_env="production", dev_login=True).check_startup()


def test_startup_needs_the_secrets() -> None:
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        Settings(secret_key="short", totp_encryption_key="k").check_startup()
    with pytest.raises(RuntimeError, match="TOTP_ENCRYPTION_KEY"):
        Settings(secret_key="x" * 32, totp_encryption_key="").check_startup()


def test_production_requires_secure_cookies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x")
    monkeypatch.setenv("REDIS_URL", "redis://x")
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
        Settings(app_env="production", cookie_secure=False).check_startup()


def test_production_requires_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        Settings(app_env="production").check_startup()
