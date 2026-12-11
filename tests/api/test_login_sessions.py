import hashlib

from sqlalchemy import text

from tests.api.conftest import PASSWORD, World

GENERIC = "Email or password is incorrect."


def test_login_sets_a_locked_down_cookie_and_returns_the_user(world: World) -> None:
    bob = world.add_user("editor", "bob@example.com", name="Bob Smith")
    browser = world.browser()
    r = browser.post("/auth/login", json={"email": "bob@example.com", "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["email"] == "bob@example.com" and body["user"]["role"] == "editor"
    assert PASSWORD not in r.text and "password_hash" not in r.text and "argon2" not in r.text
    assert body["csrf_token"]
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert bob.id


def test_every_failure_looks_the_same(world: World) -> None:
    world.add_user("reader", "real@example.com")
    world.add_user("reader", "off@example.com", disabled=True)
    outcomes = set()
    for email, pw in [
        ("real@example.com", "wrong password here"),
        ("nobody@example.com", PASSWORD),
        ("off@example.com", PASSWORD),
    ]:
        r = world.browser().post("/auth/login", json={"email": email, "password": pw})
        outcomes.add((r.status_code, r.text))
    assert outcomes == {(401, f'{{"detail":"{GENERIC}"}}')}


def test_email_is_case_insensitive(world: World) -> None:
    world.add_user("reader", "case@example.com")
    assert (
        world.browser().post("/auth/login", json={"email": "  CASE@Example.com ", "password": PASSWORD}).status_code
        == 200
    )


def test_session_cookie_is_stored_only_as_a_hash(world: World) -> None:
    person = world.add_user()
    actor = world.login(person)
    raw = actor.client.cookies["retriv_session"]
    with world.db() as db:
        ids = [r[0] for r in db.execute(text("SELECT id FROM sessions"))]
    assert ids == [hashlib.sha256(raw.encode()).hexdigest()] and raw not in ids


def test_passwords_are_hashed_with_argon2id(world: World) -> None:
    person = world.add_user()
    with world.db() as db:
        stored = db.execute(text("SELECT password_hash FROM users WHERE id = :i"), {"i": person.id}).scalar()
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


def test_five_failures_lock_the_account_for_fifteen_minutes(world: World) -> None:
    person = world.add_user()
    for _ in range(5):
        assert (
            world.browser().post("/auth/login", json={"email": person.email, "password": "nope nope nope"}).status_code
            == 401
        )
    # Even the right password is refused while locked, with the same message.
    r = world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD})
    assert (r.status_code, r.json()["detail"]) == (401, GENERIC)
    assert "account_locked" in world.audit_actions()
    world.clock.advance(minutes=14)
    assert world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).status_code == 401
    world.clock.advance(minutes=2)
    assert world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).status_code == 200


def test_a_success_resets_the_failure_count(world: World) -> None:
    person = world.add_user()
    for _ in range(4):
        world.browser().post("/auth/login", json={"email": person.email, "password": "nope nope nope"})
    world.login(person)
    for _ in range(4):
        world.browser().post("/auth/login", json={"email": person.email, "password": "nope nope nope"})
    assert world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).status_code == 200


def test_logins_are_rate_limited_per_ip(make_world) -> None:  # type: ignore[no-untyped-def]
    world: World = make_world(login_attempts_per_minute=3)
    codes = [
        world.browser().post("/auth/login", json={"email": "x@example.com", "password": "pw"}).status_code
        for _ in range(5)
    ]
    assert codes == [401, 401, 401, 429, 429]
    world.clock.advance(minutes=2)
    assert world.browser().post("/auth/login", json={"email": "x@example.com", "password": "pw"}).status_code == 401


def test_idle_sessions_end_after_eight_hours(world: World) -> None:
    actor = world.login(world.add_user())
    world.clock.advance(hours=7, minutes=59)
    assert actor.get("/me").status_code == 200  # activity keeps the session alive
    world.clock.advance(hours=7, minutes=59)
    assert actor.get("/me").status_code == 200
    world.clock.advance(hours=8, minutes=1)
    r = actor.get("/me")
    assert (r.status_code, r.json()["detail"]) == (401, "Your session ended. Sign in again.")


def test_sessions_end_after_seven_days_even_when_active(world: World) -> None:
    actor = world.login(world.add_user())
    for _ in range(23):  # active every 7 hours for 161 hours, inside the 168-hour limit
        world.clock.advance(hours=7)
        assert actor.get("/me").status_code == 200
    world.clock.advance(hours=7)  # 168 hours: seven days since sign-in
    assert actor.get("/me").status_code == 401


def test_logout_ends_the_session_for_good(world: World) -> None:
    actor = world.login(world.add_user())
    stolen = actor.client.cookies["retriv_session"]
    assert actor.post("/auth/logout").status_code == 204
    assert actor.get("/me").status_code == 401
    replay = world.browser()
    replay.client.cookies.set("retriv_session", stolen)
    assert replay.get("/me").status_code == 401


def test_a_garbage_cookie_is_just_signed_out(world: World) -> None:
    b = world.browser()
    b.client.cookies.set("retriv_session", "not-a-real-token")
    assert b.get("/me").status_code == 401
    assert world.browser().get("/me").status_code == 401


def test_sign_ins_are_audited_without_secrets(world: World) -> None:
    person = world.add_user()
    world.browser().post("/auth/login", json={"email": person.email, "password": "wrong wrong wrong"})
    world.login(person)
    assert world.audit_actions()[-2:] == ["login_failed", "login_success"]
    with world.db() as db:
        dump = " ".join(str(r) for r in db.execute(text("SELECT details, ip, target_id FROM audit_log")))
    assert PASSWORD not in dump and "wrong wrong wrong" not in dump


def test_users_can_list_and_end_their_own_sessions(world: World) -> None:
    person = world.add_user()
    laptop, phone = world.login(person), world.login(person)
    rows = laptop.get("/auth/sessions").json()
    assert len(rows) == 2 and sum(r["current"] for r in rows) == 1
    other = next(r for r in rows if not r["current"])
    assert laptop.delete(f"/auth/sessions/{other['id']}").status_code == 204
    assert phone.get("/me").status_code == 401 and laptop.get("/me").status_code == 200


def test_nobody_can_end_someone_elses_session(world: World) -> None:
    a, b = world.login(world.add_user()), world.login(world.add_user())
    victim = b.get("/auth/sessions").json()[0]["id"]
    assert a.delete(f"/auth/sessions/{victim}").status_code == 404
    assert b.get("/me").status_code == 200
