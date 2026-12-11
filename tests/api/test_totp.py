import pyotp
from sqlalchemy import text

from api import totp as totp_mod
from tests.api.conftest import PASSWORD, Actor, Person, World


def enable_totp(world: World, person: Person) -> tuple[Actor, str]:
    actor = world.login(person)
    secret = actor.post("/auth/totp/setup").json()["secret"]
    code = pyotp.TOTP(secret).at(world.clock.now)
    assert actor.post("/auth/totp/confirm", json={"code": code}).status_code == 204
    return actor, secret


def code_at(secret: str, world: World, offset_steps: int = 0) -> str:
    return pyotp.TOTP(secret).at(world.clock.now.timestamp() + 30 * offset_steps)


def test_setup_returns_a_secret_and_an_app_link_and_stores_it_encrypted(world: World) -> None:
    person = world.add_user()
    actor = world.login(person)
    body = actor.post("/auth/totp/setup").json()
    assert body["otpauth_uri"].startswith("otpauth://totp/Retriv:") and "issuer=Retriv" in body["otpauth_uri"]
    with world.db() as db:
        stored = db.execute(text("SELECT totp_secret FROM users WHERE id=:i"), {"i": person.id}).scalar()
    assert stored != body["secret"] and body["secret"] not in stored
    assert world.app.state.box.decrypt(stored) == body["secret"]


def test_confirm_needs_the_right_code(world: World) -> None:
    actor = world.login(world.add_user())
    secret = actor.post("/auth/totp/setup").json()["secret"]
    assert actor.post("/auth/totp/confirm", json={"code": "000000"}).status_code == 400
    assert actor.post("/auth/totp/confirm", json={"code": code_at(secret, world)}).status_code == 204
    assert actor.post("/auth/totp/setup").status_code == 409  # already on


def test_login_asks_for_the_code_then_accepts_it(world: World) -> None:
    person = world.add_user()
    _, secret = enable_totp(world, person)
    world.clock.advance(minutes=5)  # a new time step, so the confirm code is not reused
    b = world.browser()
    r = b.post("/auth/login", json={"email": person.email, "password": PASSWORD})
    assert r.json() == {"needs_code": True} and "set-cookie" not in r.headers
    r = b.post("/auth/login", json={"email": person.email, "password": PASSWORD, "code": code_at(secret, world)})
    assert r.status_code == 200 and "set-cookie" in r.headers


def test_a_code_cannot_be_used_twice(world: World) -> None:
    person = world.add_user()
    _, secret = enable_totp(world, person)
    world.clock.advance(minutes=5)
    code = code_at(secret, world)
    assert (
        world.browser()
        .post("/auth/login", json={"email": person.email, "password": PASSWORD, "code": code})
        .status_code
        == 200
    )
    assert (
        world.browser()
        .post("/auth/login", json={"email": person.email, "password": PASSWORD, "code": code})
        .status_code
        == 401
    )


def test_clock_drift_of_one_step_is_allowed_but_not_two(world: World) -> None:
    person = world.add_user()
    _, secret = enable_totp(world, person)
    world.clock.advance(minutes=5)
    creds = {"email": person.email, "password": PASSWORD}
    assert world.browser().post("/auth/login", json={**creds, "code": code_at(secret, world, -2)}).status_code == 401
    assert world.browser().post("/auth/login", json={**creds, "code": code_at(secret, world, -1)}).status_code == 200


def test_wrong_codes_count_toward_the_lockout(world: World) -> None:
    person = world.add_user()
    _, secret = enable_totp(world, person)
    world.clock.advance(minutes=5)
    for _ in range(5):
        r = world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD, "code": "111111"})
        assert r.status_code == 401
    r = world.browser().post(
        "/auth/login", json={"email": person.email, "password": PASSWORD, "code": code_at(secret, world)}
    )
    assert r.status_code == 401  # locked, even with a correct code


def test_turning_it_off_needs_the_password(world: World) -> None:
    person = world.add_user()
    actor, _ = enable_totp(world, person)
    assert actor.request("DELETE", "/auth/totp", json={"password": "not my password"}).status_code == 400
    assert actor.request("DELETE", "/auth/totp", json={"password": PASSWORD}).status_code == 204
    assert (
        world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).json().get("needs_code")
        is None
    )


def test_check_code_rejects_malformed_input() -> None:
    secret = pyotp.random_base32()
    for bad in ["", "12345", "1234567", "abcdef", "12 345"]:
        assert totp_mod.check_code(secret, bad, None) is None
