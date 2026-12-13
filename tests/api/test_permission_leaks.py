"""Permission-leak suite: a user must never get a restricted collection, document or count."""

import uuid
from dataclasses import dataclass

import pytest

from api import permissions
from db.models import User
from tests.api.conftest import Actor, Person, World

MISSING = uuid.UUID("00000000-0000-4000-8000-00000000dead")


@dataclass
class Org:
    world: World
    admin: Person
    editor_a: Person  # editor, edit grant on A
    reader_a: Person  # reader, read grant on A
    team_reader: Person  # reader, read B through a team
    nobody: Person  # reader, no grants
    reader_with_edit_grant: Person  # reader role, edit grant on A: role caps it at read
    editor_read_only: Person  # editor role, read grant only on A
    a: uuid.UUID
    b: uuid.UUID
    c: uuid.UUID
    doc_a: uuid.UUID
    doc_b: uuid.UUID
    doc_c: uuid.UUID
    team_b: uuid.UUID


@pytest.fixture
def org(world: World) -> Org:
    a, b, c = (world.add_collection(n) for n in ("Handbook", "Finance", "Legal"))
    doc_a, doc_b, doc_c = (
        world.add_document(a, "handbook.pdf", passages=3),
        world.add_document(b, "budget.xlsx", passages=5),
        world.add_document(c, "contracts.docx", passages=7),
    )
    admin = world.add_user("admin")
    editor_a, reader_a = world.add_user("editor"), world.add_user("reader")
    team_reader, nobody = world.add_user("reader"), world.add_user("reader")
    reader_edit, editor_ro = world.add_user("reader"), world.add_user("editor")
    team_b = world.add_team("Finance team", team_reader)
    world.grant(a, user=editor_a, level="edit")
    world.grant(a, user=reader_a, level="read")
    world.grant(b, team=team_b, level="read")
    world.grant(a, user=reader_edit, level="edit")
    world.grant(a, user=editor_ro, level="read")
    return Org(
        world,
        admin,
        editor_a,
        reader_a,
        team_reader,
        nobody,
        reader_edit,
        editor_ro,
        a,
        b,
        c,
        doc_a,
        doc_b,
        doc_c,
        team_b,
    )


def ids(db, user: Person, fn) -> set[uuid.UUID]:  # type: ignore[no-untyped-def]
    return fn(db, db.get(User, user.id))


def test_who_can_read_what(org: Org) -> None:
    with org.world.db() as db:
        read = lambda p: ids(db, p, permissions.readable_collections)  # noqa: E731
        assert read(org.admin) == {org.a, org.b, org.c}
        assert read(org.editor_a) == read(org.reader_a) == {org.a}
        assert read(org.team_reader) == {org.b}
        assert read(org.nobody) == set()
        assert read(org.reader_with_edit_grant) == read(org.editor_read_only) == {org.a}


def test_who_can_edit_what(org: Org) -> None:
    with org.world.db() as db:
        edit = lambda p: ids(db, p, permissions.editable_collections)  # noqa: E731
        assert edit(org.admin) == {org.a, org.b, org.c}
        assert edit(org.editor_a) == {org.a}
        assert edit(org.reader_a) == edit(org.team_reader) == edit(org.nobody) == set()
        assert edit(org.reader_with_edit_grant) == set()  # a reader cannot edit, whatever the grant
        assert edit(org.editor_read_only) == set()  # a read grant does not allow edits


def test_a_disabled_user_can_read_nothing(org: Org) -> None:
    with org.world.db() as db:
        user = db.get(User, org.reader_a.id)
        user.disabled = True
        assert permissions.readable_collections(db, user) == set()
        assert permissions.editable_collections(db, user) == set()


def test_collection_lists_show_only_what_the_user_can_read(org: Org) -> None:
    w = org.world
    for who, names in [
        (org.reader_a, ["Handbook"]),
        (org.team_reader, ["Finance"]),
        (org.nobody, []),
        (org.admin, ["Finance", "Handbook", "Legal"]),
    ]:
        body = w.login(who).get("/collections")
        assert [c["name"] for c in body.json()] == names
    assert w.login(org.editor_a).get("/collections").json()[0]["can_edit"] is True
    assert w.login(org.reader_a).get("/collections").json()[0]["can_edit"] is False
    assert w.login(org.editor_read_only).get("/collections").json()[0]["can_edit"] is False


def test_other_collections_never_appear_anywhere_in_a_response(org: Org) -> None:
    actor = org.world.login(org.reader_a)
    for url in ("/me", "/collections", f"/collections/{org.a}/documents", f"/documents/{org.doc_a}", "/status"):
        text = actor.get(url).text
        assert "Finance" not in text and "Legal" not in text and "budget.xlsx" not in text and "contracts" not in text


@pytest.mark.parametrize("who", ["reader_a", "editor_a", "nobody", "team_reader"])
def test_a_hidden_collection_looks_exactly_like_a_missing_one(org: Org, who: str) -> None:
    actor = org.world.login(getattr(org, who))
    hidden = org.c  # nobody in this list can read Legal
    missing = actor.get(f"/collections/{MISSING}/documents")
    r = actor.get(f"/collections/{hidden}/documents")
    assert (r.status_code, r.json()) == (missing.status_code, missing.json()) == (404, {"detail": "Not found."})
    missing_doc, hidden_doc = actor.get(f"/documents/{MISSING}"), actor.get(f"/documents/{org.doc_c}")
    assert (hidden_doc.status_code, hidden_doc.json()) == (missing_doc.status_code, missing_doc.json())


def test_users_read_their_own_documents(org: Org) -> None:
    actor = org.world.login(org.reader_a)
    docs = actor.get(f"/collections/{org.a}/documents").json()
    assert [d["name"] for d in docs] == ["handbook.pdf"]
    detail = actor.get(f"/documents/{org.doc_a}").json()
    assert detail["name"] == "handbook.pdf" and len(detail["versions"]) == 1
    assert org.world.login(org.team_reader).get(f"/documents/{org.doc_a}").status_code == 404
    assert org.world.login(org.team_reader).get(f"/documents/{org.doc_b}").status_code == 200


def test_counts_cover_only_readable_collections(org: Org) -> None:
    w = org.world
    seen = {
        name: w.login(getattr(org, name)).get("/status").json()
        for name in ("reader_a", "team_reader", "nobody", "admin")
    }
    assert (seen["reader_a"]["documents"], seen["reader_a"]["passages"]) == (1, 3)
    assert (seen["team_reader"]["documents"], seen["team_reader"]["passages"]) == (1, 5)
    assert (seen["nobody"]["documents"], seen["nobody"]["passages"], seen["nobody"]["state"]) == (0, 0, "empty")
    assert (seen["admin"]["documents"], seen["admin"]["passages"]) == (3, 15)


def test_me_lists_only_readable_collections(org: Org) -> None:
    me = org.world.login(org.team_reader).get("/me").json()
    assert [c["name"] for c in me["readable_collections"]] == ["Finance"]
    assert me["editable_collection_ids"] == []


def test_team_changes_take_effect_on_the_next_request(org: Org) -> None:
    w = org.world
    admin, reader = w.login(org.admin), w.login(org.team_reader)
    assert reader.get(f"/documents/{org.doc_b}").status_code == 200
    # removed from the team: access is gone at once, on the same session
    assert admin.patch(f"/admin/teams/{org.team_b}", json={"member_ids": []}).status_code == 200
    assert reader.get(f"/documents/{org.doc_b}").status_code == 404
    assert reader.get("/collections").json() == []
    # added back
    admin.patch(f"/admin/teams/{org.team_b}", json={"member_ids": [str(org.team_reader.id)]})
    assert reader.get(f"/documents/{org.doc_b}").status_code == 200
    # team deleted: grants go with it
    assert admin.delete(f"/admin/teams/{org.team_b}").status_code == 204
    assert reader.get(f"/documents/{org.doc_b}").status_code == 404


def test_changing_access_takes_effect_at_once(org: Org) -> None:
    admin, reader = org.world.login(org.admin), org.world.login(org.nobody)
    assert reader.get(f"/collections/{org.c}/documents").status_code == 404
    grant = {"read": {"user_ids": [str(org.nobody.id)]}, "edit": {}}
    assert admin.put(f"/collections/{org.c}/access", json=grant).status_code == 200
    assert reader.get(f"/collections/{org.c}/documents").status_code == 200
    assert admin.put(f"/collections/{org.c}/access", json={}).status_code == 200  # revoke all
    assert reader.get(f"/collections/{org.c}/documents").status_code == 404


def test_a_user_with_both_a_direct_and_a_team_grant_sees_the_collection_once(org: Org) -> None:
    org.world.grant(org.b, user=org.team_reader, level="read")
    assert [c["name"] for c in org.world.login(org.team_reader).get("/collections").json()] == ["Finance"]


# --------------------------------------------------------------- every route


PUBLIC = {
    ("GET", "/api/health"),
    ("GET", "/api/health/ready"),
    ("GET", "/api/public-config"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/set-password"),
}


def _routes(world: World) -> list[tuple[str, str]]:
    """Every endpoint, read from the OpenAPI schema so no route can be missed."""
    return sorted((m.upper(), p) for p, ops in world.app.openapi()["paths"].items() for m in ops)


def _fill(path: str) -> str:
    return (
        path.replace("{session_id}", "abc")
        .replace("{user_id}", str(MISSING))
        .replace("{team_id}", str(MISSING))
        .replace("{collection_id}", str(MISSING))
        .replace("{document_id}", str(MISSING))
    )


def test_every_route_needs_a_signed_in_user(org: Org) -> None:
    anon = org.world.browser()
    checked = 0
    for method, path in _routes(org.world):
        if (method, path) in PUBLIC:
            continue
        r = anon.client.request(method, _fill(path))
        assert r.status_code == 401, f"{method} {path} answered {r.status_code} without a session"
        checked += 1
    assert checked >= 20


ADMIN_ONLY = [
    ("GET", "/admin/users", None),
    ("POST", "/admin/users", {"email": "x@example.com", "name": "X"}),
    ("PATCH", f"/admin/users/{MISSING}", {"role": "reader"}),
    ("POST", f"/admin/users/{MISSING}/reset-password", None),
    ("GET", "/admin/teams", None),
    ("POST", "/admin/teams", {"name": "T"}),
    ("PATCH", f"/admin/teams/{MISSING}", {"name": "T"}),
    ("DELETE", f"/admin/teams/{MISSING}", None),
    ("POST", "/collections", {"name": "New"}),
    ("GET", f"/collections/{MISSING}/access", None),
    ("PUT", f"/collections/{MISSING}/access", {}),
]


@pytest.mark.parametrize("who", ["reader_a", "editor_a", "nobody", "reader_with_edit_grant"])
@pytest.mark.parametrize("method,path,body", ADMIN_ONLY)
def test_admin_routes_refuse_everyone_else(org: Org, who: str, method: str, path: str, body: object) -> None:
    actor: Actor = org.world.login(getattr(org, who))
    r = actor.request(method, path, json=body)
    assert r.status_code == 403, f"{who} {method} {path} -> {r.status_code}"
    assert r.json()["detail"] == "You don't have permission to do that."


def test_admin_sees_every_collection_through_the_same_filter(org: Org) -> None:
    admin = org.world.login(org.admin)
    for coll in (org.a, org.b, org.c):
        assert admin.get(f"/collections/{coll}/documents").status_code == 200
    assert admin.get(f"/documents/{org.doc_c}").status_code == 200
    assert admin.get(f"/documents/{MISSING}").status_code == 404
