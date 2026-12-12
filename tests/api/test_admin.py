import uuid

import pytest
from sqlalchemy import text

from api.users import CreateAdminError, create_admin
from tests.api.conftest import PASSWORD, Person, World


def test_invites_reject_duplicate_and_bad_emails(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    body = {"email": "dup@example.com", "name": "Dup", "role": "editor"}
    assert admin.post("/admin/users", json=body).status_code == 201
    assert admin.post("/admin/users", json={**body, "email": "DUP@example.com"}).status_code == 409
    assert admin.post("/admin/users", json={**body, "email": "not-an-email"}).status_code == 422
    assert admin.post("/admin/users", json={**body, "email": "z@example.com", "role": "owner"}).status_code == 422


def test_the_setup_link_is_not_stored_or_listed(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    r = admin.post("/admin/users", json={"email": "n@example.com", "name": "N", "role": "reader"})
    token = r.json()["setup_link"].split("token=")[1]
    with world.db() as db:
        stored = [r[0] for r in db.execute(text("SELECT token_hash FROM password_resets"))]
    assert token not in stored and len(stored) == 1
    assert token not in admin.get("/admin/users").text


def test_user_list_shows_status_and_teams(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    person = world.add_user("reader", "p@example.com")
    team = world.add_team("Ops", person)
    row = next(u for u in admin.get("/admin/users").json() if u["email"] == "p@example.com")
    assert row["team_ids"] == [str(team)] and row["totp_enabled"] is False and row["disabled"] is False
    assert "password_hash" not in str(row) and "totp_secret" not in str(row)


def test_teams_crud(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    a, b = world.add_user(), world.add_user()
    r = admin.post("/admin/teams", json={"name": "Ops", "member_ids": [str(a.id)]})
    assert r.status_code == 201 and r.json()["member_ids"] == [str(a.id)]
    tid = r.json()["id"]
    assert admin.post("/admin/teams", json={"name": "Ops"}).status_code == 409
    assert admin.patch(f"/admin/teams/{tid}", json={"name": "Platform", "member_ids": [str(b.id)]}).json() == {
        "id": tid,
        "name": "Platform",
        "member_ids": [str(b.id)],
    }
    bad = "00000000-0000-4000-8000-000000000001"
    assert admin.patch(f"/admin/teams/{tid}", json={"member_ids": [bad]}).status_code == 422
    assert admin.delete(f"/admin/teams/{tid}").status_code == 204
    assert admin.get("/admin/teams").json() == []


def test_collections_and_access(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    person = world.add_user()
    cid = admin.post("/collections", json={"name": "HR", "description": "People docs"}).json()["id"]
    assert admin.post("/collections", json={"name": "HR"}).status_code == 409
    body = {"read": {"user_ids": [str(person.id)]}, "edit": {}}
    assert admin.put(f"/collections/{cid}/access", json=body).json()["read"]["user_ids"] == [str(person.id)]
    assert admin.get(f"/collections/{cid}/access").json()["read"]["user_ids"] == [str(person.id)]
    bad = "00000000-0000-4000-8000-000000000001"
    assert admin.put(f"/collections/{cid}/access", json={"read": {"user_ids": [bad]}}).status_code == 422
    assert admin.put(f"/collections/{cid}/access", json={"read": {"team_ids": [bad]}}).status_code == 422


def test_admin_actions_are_audited(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    person = world.add_user()
    admin.post("/admin/users", json={"email": "n@example.com", "name": "N"})
    admin.patch(f"/admin/users/{person.id}", json={"role": "editor"})
    admin.post(f"/admin/users/{person.id}/reset-password")
    cid = admin.post("/collections", json={"name": "X"}).json()["id"]
    admin.put(f"/collections/{cid}/access", json={})
    admin.post("/admin/teams", json={"name": "T"})
    actions = set(world.audit_actions())
    assert {
        "user_invited",
        "user_updated",
        "password_reset_issued",
        "collection_created",
        "access_changed",
        "team_created",
    } <= actions


def test_unknown_users_and_teams_are_404(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    gone = "00000000-0000-4000-8000-000000000002"
    assert admin.patch(f"/admin/users/{gone}", json={"name": "x"}).status_code == 404
    assert admin.post(f"/admin/users/{gone}/reset-password").status_code == 404
    assert admin.delete(f"/admin/teams/{gone}").status_code == 404


# ------------------------------------------------------------- create-admin


def test_create_admin_makes_a_working_admin_with_no_default_password(world: World) -> None:
    with world.db() as db:
        user = create_admin(db, world.app.state.hasher, email="Boss@Example.com", name="The Boss", password=PASSWORD)
        assert (user.email, user.role, user.must_change_password) == ("boss@example.com", "admin", False)
    assert (
        world.browser().post("/auth/login", json={"email": "boss@example.com", "password": PASSWORD}).status_code == 200
    )
    assert "user_created" in world.audit_actions()
    with world.db() as db:
        assert db.execute(text("SELECT count(*) FROM users")).scalar() == 1  # no seeded accounts


@pytest.mark.parametrize("password,problem", [("short", "at least 12"), ("Password123456", "too common")])
def test_create_admin_applies_the_password_rules(world: World, password: str, problem: str) -> None:
    with world.db() as db, pytest.raises(CreateAdminError, match=problem):
        create_admin(db, world.app.state.hasher, email="a@example.com", name="Admin", password=password)


def test_create_admin_refuses_a_duplicate_email(world: World) -> None:
    world.add_user("reader", "dup@example.com")
    with world.db() as db, pytest.raises(CreateAdminError, match="already exists"):
        create_admin(db, world.app.state.hasher, email="dup@example.com", name="Dup", password=PASSWORD)


def test_the_first_admin_can_be_created_from_a_script_without_a_terminal(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    from api import users
    from api.config import get_settings

    monkeypatch.setenv("DATABASE_URL", world.settings.database_url)
    get_settings.cache_clear()
    passphrase = "a long enough passphrase for tests 42"
    monkeypatch.setattr("sys.stdin", io.StringIO(passphrase + "\n"))
    assert users.main(["create-admin", "--email", "cli@example.com", "--name", "Cli Admin", "--password-stdin"]) == 0
    out = capsys.readouterr()
    assert passphrase not in out.out + out.err  # never echoed
    admin = world.login(Person(uuid.UUID(int=0), "cli@example.com", passphrase))  # can sign in with it
    assert admin.get("/me").json()["user"]["role"] == "admin"

    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    assert users.main(["create-admin", "--email", "weak@example.com", "--name", "Weak", "--password-stdin"]) == 1
    assert "weak@example.com" not in str(world.audit_actions())
    get_settings.cache_clear()
