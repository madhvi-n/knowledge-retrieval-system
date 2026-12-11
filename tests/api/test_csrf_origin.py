from tests.api.conftest import ORIGIN, PASSWORD, World


def test_state_changing_requests_need_the_csrf_token(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    body = {"name": "Policies"}
    assert admin.post("/collections", json=body, headers={"X-CSRF-Token": ""}).status_code == 403
    assert admin.post("/collections", json=body, headers={"X-CSRF-Token": "f" * 64}).status_code == 403
    assert admin.post("/collections", json=body).status_code == 201
    assert admin.get("/collections", headers={"X-CSRF-Token": ""}).status_code == 200  # reads need none


def test_a_token_from_another_session_does_not_work(world: World) -> None:
    a, b = world.login(world.add_user("admin")), world.login(world.add_user("admin"))
    r = a.post("/collections", json={"name": "X"}, headers={"X-CSRF-Token": b.csrf})
    assert r.status_code == 403


def test_the_csrf_message_is_plain_english(world: World) -> None:
    admin = world.login(world.add_user("admin"))
    r = admin.post("/collections", json={"name": "X"}, headers={"X-CSRF-Token": "bad"})
    assert "could not be verified" in r.json()["detail"]


def test_cross_site_browser_requests_are_blocked_even_for_login(world: World) -> None:
    person = world.add_user()
    creds = {"email": person.email, "password": PASSWORD}
    b = world.browser()
    assert b.post("/auth/login", json=creds, headers={"Origin": "https://evil.example"}).status_code == 403
    assert b.post("/auth/login", json=creds, headers={"Origin": "null"}).status_code == 403
    assert b.post("/auth/login", json=creds, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert b.post("/auth/login", json=creds, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert b.post("/auth/login", json=creds, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_requests_with_no_origin_header_still_need_the_token(world: World) -> None:
    """Scripts send no Origin, so only the CSRF token protects a signed-in session."""
    admin = world.login(world.add_user("admin"))
    no_origin = {"Origin": ""}
    del admin.client.headers["Origin"]
    assert admin.post("/collections", json={"name": "X"}, headers={"X-CSRF-Token": ""}).status_code == 403
    assert no_origin is not None


def test_extra_origins_can_be_allowed_by_configuration(make_world) -> None:  # type: ignore[no-untyped-def]
    world: World = make_world(allowed_origins="https://app.example.com")
    person = world.add_user()
    creds = {"email": person.email, "password": PASSWORD}
    b = world.browser()
    assert (
        b.post(
            "/auth/login", json=creds, headers={"Origin": "https://app.example.com", "Sec-Fetch-Site": "same-site"}
        ).status_code
        == 200
    )
    assert b.post("/auth/login", json=creds, headers={"Origin": "https://other.example.com"}).status_code == 403
    assert ORIGIN
