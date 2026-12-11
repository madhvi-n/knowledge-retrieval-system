import pytest

from api.security import password_problems
from tests.api.conftest import PASSWORD, World

NEW = "a fresh passphrase for checking"


def invite(world: World, admin, email: str = "new@example.com", role: str = "reader") -> str:  # type: ignore[no-untyped-def]
    r = admin.post("/admin/users", json={"email": email, "name": "New Person", "role": role})
    assert r.status_code == 201, r.text
    link = r.json()["setup_link"]
    assert link.startswith("/set-password?token=")
    return link.split("token=")[1]


def test_invite_link_sets_a_password_once(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    token = invite(world, admin)
    anon = world.browser()
    assert anon.post("/auth/set-password", json={"token": token, "new_password": NEW}).status_code == 204
    assert anon.post("/auth/set-password", json={"token": token, "new_password": NEW + "x"}).status_code == 400
    assert world.browser().post("/auth/login", json={"email": "new@example.com", "password": NEW}).status_code == 200


def test_links_expire_after_24_hours(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    token = invite(world, admin)
    world.clock.advance(hours=25)
    assert world.browser().post("/auth/set-password", json={"token": token, "new_password": NEW}).status_code == 400


def test_a_new_link_replaces_the_old_one(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    old = invite(world, admin)
    uid = admin.get("/admin/users").json()
    target = next(u for u in uid if u["email"] == "new@example.com")["id"]
    new = admin.post(f"/admin/users/{target}/reset-password").json()["setup_link"].split("token=")[1]
    anon = world.browser()
    assert anon.post("/auth/set-password", json={"token": old, "new_password": NEW}).status_code == 400
    assert anon.post("/auth/set-password", json={"token": new, "new_password": NEW}).status_code == 204


def test_a_weak_password_is_refused_and_the_link_still_works(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    token = invite(world, admin)
    anon = world.browser()
    r = anon.post("/auth/set-password", json={"token": token, "new_password": "short"})
    assert r.status_code == 422 and "at least 12" in r.json()["detail"]
    assert anon.post("/auth/set-password", json={"token": token, "new_password": NEW}).status_code == 204


def test_unknown_tokens_get_one_plain_message(world: World) -> None:
    r = world.browser().post("/auth/set-password", json={"token": "nope", "new_password": NEW})
    assert r.status_code == 400 and "invalid or has expired" in r.json()["detail"]


@pytest.mark.parametrize(
    "password,expected",
    [
        ("short1!", "at least 12"),
        ("Password123456", "too common"),
        ("qwertyuiop1234", "too common"),
        ("aaaaaaaaaaaaaaaa", "too common"),
        ("Welcome2024!!!!", "too common"),
        ("alice.jones-2024-x", "name or email"),
    ],
)
def test_password_rules(password: str, expected: str) -> None:
    problems = " ".join(password_problems(password, email="alice.jones@example.com", name="Alice Jones"))
    assert expected in problems


def test_good_passphrases_pass() -> None:
    assert password_problems(NEW, email="a@example.com", name="Sam") == []
    assert password_problems(PASSWORD) == []


def test_first_sign_in_forces_a_new_password(world: World) -> None:
    person = world.add_user("reader", must_change=True)
    other_device = world.login(person)
    actor = world.login(person)
    r = actor.get("/collections")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "password_change_required"
    assert actor.get("/me").status_code == 200 and actor.get("/me").json()["user"]["must_change_password"]
    assert actor.post("/auth/password", json={"current_password": PASSWORD, "new_password": NEW}).status_code == 200
    assert actor.get("/collections").status_code == 200
    assert other_device.get("/me").status_code == 401  # other sessions ended


def test_changing_a_password_checks_the_current_one_and_the_rules(world: World) -> None:
    actor = world.login(world.add_user())
    assert (
        actor.post("/auth/password", json={"current_password": "wrong wrong wrong", "new_password": NEW}).status_code
        == 400
    )
    assert (
        actor.post("/auth/password", json={"current_password": PASSWORD, "new_password": PASSWORD}).status_code == 422
    )
    assert actor.post("/auth/password", json={"current_password": PASSWORD, "new_password": "tiny"}).status_code == 422


def test_after_a_change_the_new_password_works_and_the_old_one_does_not(world: World) -> None:
    person = world.add_user()
    actor = world.login(person)
    r = actor.post("/auth/password", json={"current_password": PASSWORD, "new_password": NEW})
    actor.csrf = r.json()["csrf_token"]  # the current device stays signed in with a fresh session
    assert actor.get("/me").status_code == 200
    assert world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).status_code == 401
    assert world.browser().post("/auth/login", json={"email": person.email, "password": NEW}).status_code == 200


def test_admin_reset_ends_sessions_and_forces_a_change(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    person = world.add_user()
    victim = world.login(person)
    assert admin.post(f"/admin/users/{person.id}/reset-password").status_code == 200
    assert victim.get("/me").status_code == 401
    again = world.login(person)
    assert again.get("/me").json()["user"]["must_change_password"] is True


def test_role_change_and_disable_end_sessions(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    person = world.add_user()
    s1 = world.login(person)
    assert admin.patch(f"/admin/users/{person.id}", json={"role": "editor"}).status_code == 200
    assert s1.get("/me").status_code == 401
    s2 = world.login(person)
    assert s2.get("/me").json()["user"]["role"] == "editor"
    assert admin.patch(f"/admin/users/{person.id}", json={"disabled": True}).status_code == 200
    assert s2.get("/me").status_code == 401
    assert world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).status_code == 401


def test_the_last_admin_cannot_be_demoted_or_disabled(world: World) -> None:
    me = world.add_user("admin")
    admin = world.login(me)
    assert admin.patch(f"/admin/users/{me.id}", json={"role": "reader"}).status_code == 409
    assert admin.patch(f"/admin/users/{me.id}", json={"disabled": True}).status_code == 409
    world.add_user("admin")
    assert admin.patch(f"/admin/users/{me.id}", json={"role": "reader"}).status_code == 200
