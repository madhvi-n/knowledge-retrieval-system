"""Security headers, the host allowlist, closed CORS, per-user rate limits and per-collection monthly budgets."""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from api.config import Settings
from api.guards import API_CSP, SecurityHeadersMiddleware, host_allowed
from db.models import AuditLog, UsageEvent, User
from tests import files
from tests.api.asking import ask
from tests.api.conftest import World
from tests.api.site import Site, attach

QUESTION = "How many days of annual leave do employees receive?"


def ready(site: Site) -> Site:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    return site


# ----------------------------------------------------------------------------- headers


def test_every_response_carries_the_security_headers_including_refusals(site: Site) -> None:
    for response in (
        site.as_(site.reader).get("/me"),
        site.world.browser().get("/me"),  # 401: signed out
        site.world.browser().get("/health"),
        site.as_(site.reader).get(f"/documents/{uuid.uuid4()}"),  # 404
    ):
        h = response.headers
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"
        assert h["content-security-policy"] == API_CSP and "frame-ancestors 'none'" in API_CSP
        assert h["cache-control"] == "no-store"
        assert "strict-transport-security" not in h  # only in production


async def _call(middleware: Any, path: str = "/x") -> dict[bytes, bytes]:
    sent: list[dict[str, Any]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": [(b"x-content-type-options", b"custom")]})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> dict[str, Any]:
        return {"type": "http.request"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await middleware(app)({"type": "http", "path": path, "headers": []}, receive, send)
    return dict(sent[0]["headers"])


@pytest.mark.anyio
async def test_hsts_is_added_in_production_only_and_existing_headers_are_kept() -> None:
    def make(production: bool, docs: bool = False) -> Callable[[Any], Any]:
        return lambda app: SecurityHeadersMiddleware(app, production=production, docs=docs)

    prod = await _call(make(True))
    assert prod[b"strict-transport-security"].startswith(b"max-age=31536000")
    assert prod[b"x-content-type-options"] == b"custom"  # not overwritten
    assert b"strict-transport-security" not in await _call(make(False))


@pytest.mark.anyio
async def test_the_interactive_docs_get_no_csp_in_development_only() -> None:
    dev = lambda app: SecurityHeadersMiddleware(app, production=False, docs=True)  # noqa: E731
    assert b"content-security-policy" not in await _call(dev, "/api/docs")
    assert b"content-security-policy" in await _call(dev, "/api/me")
    prod = lambda app: SecurityHeadersMiddleware(app, production=True, docs=False)  # noqa: E731
    assert b"content-security-policy" in await _call(prod, "/api/docs")


# ------------------------------------------------------------------------- host allowlist


@pytest.mark.parametrize(
    ("host", "allowed", "expected"),
    [
        ("app.example.com", {"app.example.com"}, True),
        ("APP.example.com:443", {"app.example.com"}, True),
        ("evil.example.org", {"app.example.com"}, False),
        ("a.example.com", {"*.example.com"}, True),
        ("example.com", {"*.example.com"}, False),
        ("app.example.com.evil.io", {"app.example.com"}, False),
        ("", {"app.example.com"}, False),
    ],
)
def test_host_matching(host: str, allowed: set[str], expected: bool) -> None:
    assert host_allowed(host, allowed) is expected


def test_an_unlisted_host_is_refused_but_the_health_probe_is_not(make_world: Any) -> None:
    w: World = make_world(allowed_hosts="app.example.com")
    browser = w.browser()
    refused = browser.get("/me")  # the test client's host is "testserver"
    assert refused.status_code == 400 and refused.json()["detail"] == "This address is not served here."
    assert browser.get("/health").status_code == 200  # platform probes call the container by its own address
    assert browser.get("/me", headers={"Host": "app.example.com"}).status_code == 401  # reached the app, signed out


def test_production_refuses_to_start_without_an_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h/db")
    monkeypatch.setenv("REDIS_URL", "redis://h:6379/0")
    base = {"app_env": "production", "secret_key": "x" * 40, "totp_encryption_key": "k", "cookie_secure": True}
    with pytest.raises(RuntimeError, match="ALLOWED_HOSTS is required in production"):
        Settings(**base).check_startup()  # type: ignore[arg-type]
    Settings(**base, allowed_hosts="app.example.com").check_startup()  # type: ignore[arg-type]


# --------------------------------------------------------------------------------- CORS


def test_cors_is_closed(site: Site) -> None:
    actor = site.as_(site.reader)
    evil = {"Origin": "https://evil.example"}
    for response in (
        actor.get("/me", headers=evil),
        actor.request("OPTIONS", "/me", headers={**evil, "Access-Control-Request-Method": "GET"}),
    ):
        assert not any(k.lower().startswith("access-control-") for k in response.headers)


# ------------------------------------------------------------------------- rate limits


def test_questions_are_limited_per_user_per_minute_and_the_window_resets(make_world: Any) -> None:
    w: World = make_world(questions_per_minute=3)
    site = ready(Site(w))
    reader = site.as_(site.reader)
    for _ in range(3):
        ask(reader, QUESTION)
    blocked = reader.post("/ask", json={"question": QUESTION})
    assert blocked.status_code == 429 and "going a bit fast" in blocked.json()["detail"]
    assert blocked.headers["retry-after"] == "60"
    assert ask(site.as_(site.editor), QUESTION)  # someone else has their own allowance
    w.clock.advance(seconds=61)
    assert ask(reader, QUESTION)


def test_a_daily_cap_applies_on_top(make_world: Any) -> None:
    w: World = make_world(questions_per_minute=100, questions_per_day=2)
    site = ready(Site(w))
    reader = site.as_(site.reader)
    ask(reader, QUESTION)
    ask(reader, QUESTION)
    assert reader.post("/ask", json={"question": QUESTION}).status_code == 429
    w.clock.advance(hours=24)
    assert ask(site.as_(site.reader), QUESTION)  # the old session expired in the meantime, so sign in again


def test_uploads_and_settings_changes_share_one_per_user_allowance(make_world: Any) -> None:
    w: World = make_world(changes_per_minute=3)
    site = Site(w)
    editor = site.as_(site.editor)
    doc = site.one("a.txt", files.text_bytes())  # change 1
    assert site.upload(site.editor, ("b.txt", files.text_bytes())).status_code == 200  # change 2
    assert editor.put(f"/documents/{doc}", files=[attach("c.txt", files.text_bytes(), "file")]).status_code in (
        200,
        409,
    )  # 3
    blocked = site.upload(site.editor, ("d.txt", files.text_bytes()))
    assert blocked.status_code == 429 and "going a bit fast" in blocked.json()["detail"]
    admin = site.as_(site.admin)  # a different person has an allowance of their own
    for size in (4, 5, 6):
        assert admin.put("/settings", json={"settings": {"top_k_final": size}}).status_code == 200
    assert admin.put("/settings", json={"settings": {"top_k_final": 7}}).status_code == 429


def test_a_limit_of_zero_turns_it_off(make_world: Any) -> None:
    w: World = make_world(questions_per_minute=0, questions_per_day=0)
    site = ready(Site(w))
    reader = site.as_(site.reader)
    for _ in range(5):
        ask(reader, QUESTION)


# ---------------------------------------------------------------------------- budgets


def spend(world: World, cost: float, collections: list[uuid.UUID], *, when: Any = None) -> None:
    with world.db() as db:
        db.add(
            UsageEvent(
                user_id=None,
                collection_ids=[str(c) for c in collections],
                kind="answer",
                provider="fake",
                model="fake",
                input_tokens=1,
                output_tokens=1,
                cost_usd=cost,
                created_at=when or world.clock.now,
            )
        )
        db.commit()


def test_a_collection_that_used_its_budget_stops_new_questions_until_it_is_raised(site: Site) -> None:
    ready(site)
    admin = site.as_(site.admin)
    assert admin.patch(f"/collections/{site.collection}", json={"monthly_budget_usd": 0.05}).status_code == 200
    reader = site.as_(site.reader)
    assert ask(reader, QUESTION)  # nothing spent yet
    spend(site.world, 0.05, [site.collection])
    blocked = reader.post("/ask", json={"question": QUESTION})
    assert blocked.status_code == 429
    detail = blocked.json()["detail"]
    assert detail["code"] == "budget_reached" and "Handbook" in detail["message"]
    assert admin.patch(f"/collections/{site.collection}", json={"monthly_budget_usd": 1.0}).status_code == 200
    assert ask(reader, QUESTION)  # raised: asking works again
    assert (
        admin.patch(f"/collections/{site.collection}", json={"monthly_budget_usd": None}).json()["monthly_budget_usd"]
        is None
    )


def test_last_months_spending_does_not_count(site: Site) -> None:
    ready(site)
    site.as_(site.admin).patch(f"/collections/{site.collection}", json={"monthly_budget_usd": 0.05})
    spend(site.world, 5.0, [site.collection], when=site.world.clock.now - timedelta(days=40))
    assert ask(site.as_(site.reader), QUESTION)


def test_an_answer_that_searched_two_collections_splits_its_cost_between_them(site: Site) -> None:
    admin = site.as_(site.admin)
    spend(site.world, 0.08, [site.collection, site.other])
    by_name = {c["name"]: c for c in admin.get("/collections").json()}
    assert by_name["Handbook"]["spent_usd"] == pytest.approx(0.04) and by_name["Finance"]["spent_usd"] == pytest.approx(
        0.04
    )
    assert all(c["spent_usd"] is None for c in site.as_(site.reader).get("/collections").json())  # admins only


def test_only_the_collection_over_budget_blocks_and_narrowing_the_scope_works(site: Site) -> None:
    ready(site)
    admin = site.as_(site.admin)
    admin.patch(f"/collections/{site.other}", json={"monthly_budget_usd": 0.01})
    spend(site.world, 0.5, [site.other])
    admin_asker = admin  # admins can read every collection
    assert admin_asker.post("/ask", json={"question": QUESTION}).status_code == 429  # all collections include Finance
    assert ask(admin_asker, QUESTION, collection_ids=[str(site.collection)])  # Handbook alone is fine


def test_editing_a_collection_is_admin_only_audited_and_names_stay_unique(site: Site) -> None:
    url = f"/collections/{site.collection}"
    for who in (site.editor, site.reader, site.outsider):
        assert site.as_(who).patch(url, json={"description": "x"}).status_code in (403, 404)
    admin = site.as_(site.admin)
    r = admin.patch(url, json={"description": "Policies", "monthly_budget_usd": 12.5})
    assert r.status_code == 200 and r.json()["description"] == "Policies" and r.json()["monthly_budget_usd"] == 12.5
    assert admin.patch(url, json={"name": "Finance"}).status_code == 409
    assert admin.patch(url, json={"monthly_budget_usd": -1}).status_code == 422
    assert admin.patch(f"/collections/{uuid.uuid4()}", json={"description": "x"}).status_code == 404
    with site.world.db() as db:
        actions = [a.action for a in db.query(AuditLog).order_by(AuditLog.created_at)]
    assert actions.count("collection_updated") == 1  # the failed attempts changed nothing
    assert admin.post("/collections", json={"name": "Legal", "monthly_budget_usd": 3}).json()["monthly_budget_usd"] == 3


# ------------------------------------------------------------------------ API docs in production


def test_the_interactive_docs_exist_in_development_and_not_in_production(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cryptography.fernet import Fernet
    from fastapi.testclient import TestClient

    from api.main import create_app

    assert site.as_(site.reader).get("/openapi.json").status_code == 200  # development: on
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1/db")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    production = Settings(
        app_env="production",
        secret_key="x" * 40,
        totp_encryption_key=Fernet.generate_key().decode(),  # made up for this test only
        cookie_secure=True,
        allowed_hosts="app.example.com",
        database_url="postgresql+psycopg://u:p@127.0.0.1/db",
    )
    client = TestClient(create_app(production), base_url="https://app.example.com")
    for path in ("/api/docs", "/api/redoc", "/api/openapi.json"):
        assert client.get(path).status_code == 404
    assert client.get("/api/health").headers["strict-transport-security"].startswith("max-age=")


# ------------------------------------------------------------------------ public config


def test_the_public_config_needs_no_sign_in_and_shows_analytics_only_when_configured(make_world: Any) -> None:
    off: World = make_world()
    body = off.browser().get("/public-config").json()
    assert body["analytics"] is None and body["organisation"] is None and body["contact"] is None
    assert body["uploads"]["max_files"] == off.app.state.settings.max_files_per_upload  # limits come from the server
    assert body["uploads"]["max_mb"] == off.app.state.settings.max_upload_mb
    assert "PDF" in body["uploads"]["supported"]
    assert body["policy"] == {"version": 1, "updated": None}
    assert body["stand_in_model"] is False
    on: World = make_world(
        posthog_key="phc_test_public_project_key",
        posthog_host="https://eu.i.posthog.com/",
        organisation_name="Example Ltd",
        cookie_policy_contact="privacy@example.com",
        cookie_policy_version=3,
        cookie_policy_updated="1 January 2027",
    )
    r = on.browser().get("/public-config")
    assert r.status_code == 200
    assert r.json() == {
        "analytics": {"key": "phc_test_public_project_key", "host": "https://eu.i.posthog.com"},
        "organisation": "Example Ltd",
        "contact": "privacy@example.com",
        "policy": {"version": 3, "updated": "1 January 2027"},
        "stand_in_model": False,
        "uploads": r.json()["uploads"],
    }
    assert "secret" not in r.text.lower() and "database" not in r.text.lower()  # no other setting leaks into it


@pytest.mark.parametrize(
    ("app_env", "provider", "expected"),
    [
        ("production", "fake", True),  # the stand-in in production: the page must say so
        ("production", "anthropic", False),
        ("test", "fake", False),  # tests and local demos use it on purpose
    ],
)
def test_the_public_config_says_when_production_answers_with_the_stand_in(
    monkeypatch: pytest.MonkeyPatch, app_env: str, provider: str, expected: bool
) -> None:
    from cryptography.fernet import Fernet
    from fastapi.testclient import TestClient

    from api.main import create_app

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1/db")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    settings = Settings(
        app_env=app_env,
        answer_provider=provider,
        secret_key="x" * 40,
        totp_encryption_key=Fernet.generate_key().decode(),  # made up for this test only
        cookie_secure=True,
        allowed_hosts="app.example.com",
        database_url="postgresql+psycopg://u:p@127.0.0.1/db",
    )
    body = TestClient(create_app(settings), base_url="https://app.example.com").get("/api/public-config").json()
    assert body["stand_in_model"] is expected
    assert Settings(app_env=app_env, answer_provider=provider).stand_in_model is expected
    assert Settings(app_env=app_env, model_provider=provider).stand_in_model is expected  # also when it is the default


def test_a_daily_ceiling_for_everyone_stops_questions_once_it_is_used_up(make_world: Callable[..., World]) -> None:
    w: World = make_world(daily_spend_limit_usd=1.0)
    site = Site(w)
    ready(site)
    reader = site.as_(site.reader)
    assert ask(reader, QUESTION)
    spend(w, 1.0, [site.collection])  # someone else's questions used the allowance
    blocked = reader.post("/ask", json={"question": QUESTION})
    assert blocked.status_code == 429 and blocked.json()["detail"]["code"] == "daily_limit_reached"
    w.clock.advance(hours=25)  # a new day (and the old session has expired)
    assert ask(site.as_(site.reader), QUESTION)


def test_new_collections_start_with_the_default_budget_unless_one_is_given(make_world: Callable[..., World]) -> None:
    w: World = make_world(new_collection_budget_usd=25.0)
    site = Site(w)
    admin = site.as_(site.admin)
    made = admin.post("/collections", json={"name": "Legal"}).json()
    assert made["monthly_budget_usd"] == 25.0
    own = admin.post("/collections", json={"name": "Ops", "monthly_budget_usd": 5.0}).json()
    assert own["monthly_budget_usd"] == 5.0


def test_admin_pages_can_require_two_step_codes(make_world: Callable[..., World]) -> None:
    w: World = make_world(require_admin_totp=True)
    admin, reader = w.add_user("admin"), w.add_user("reader")
    boss = w.login(admin)
    blocked = boss.get("/admin/users")
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "two_step_required"
    assert boss.get("/me").status_code == 200  # the Account page is still reachable, so they can switch it on
    assert w.login(reader).get("/me").status_code == 200  # readers are not affected
    with w.db() as db:  # the admin turns two-step codes on
        user = db.get(User, admin.id)
        assert user is not None
        user.totp_enabled = True
        db.commit()
    assert boss.get("/admin/users").status_code == 200
