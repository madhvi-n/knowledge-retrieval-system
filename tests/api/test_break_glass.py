"""What an operator can do from the command line when the web app cannot help, and what the audit log keeps."""

import json
from datetime import UTC, datetime

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text

from api import users
from api.security import SecretBox
from db.models import AuditLog
from tests.api.conftest import PASSWORD, World


def test_failed_sign_ins_for_unknown_accounts_keep_no_raw_text(world: World) -> None:
    pasted = "hunter2-a-password-pasted-in-the-email-box"
    world.browser().post("/auth/login", json={"email": pasted, "password": "whatever whatever"})
    with world.db() as db:
        rows = [str(r) for r in db.execute(text("SELECT details FROM audit_log WHERE action = 'login_failed'"))]
    assert rows and not any("hunter2" in r or pasted in r for r in rows)
    assert all("email_sha256" in r for r in rows)  # a fingerprint, so repeat attempts can still be matched


def test_unlock_lets_a_locked_account_sign_in_again(world: World) -> None:
    person = world.add_user()
    for _ in range(5):
        world.browser().post("/auth/login", json={"email": person.email, "password": "nope nope nope"})
    assert world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).status_code == 401
    with world.db() as db:
        assert users.unlock(db, email=person.email.upper()) is True
        assert users.unlock(db, email="nobody@example.com") is False
    assert world.browser().post("/auth/login", json={"email": person.email, "password": PASSWORD}).status_code == 200
    assert "account_unlocked" in world.audit_actions()


def test_end_all_sessions_signs_everyone_out(world: World) -> None:
    a, b = world.add_user(), world.add_user()
    first, second = world.login(a), world.login(b)
    assert first.get("/me").status_code == 200 and second.get("/me").status_code == 200
    with world.db() as db:
        assert users.end_all_sessions(db) == 2
    assert first.get("/me").status_code == 401 and second.get("/me").status_code == 401
    assert "all_sessions_ended" in world.audit_actions()


def test_a_rotated_totp_key_still_decrypts_old_secrets_until_they_are_reencrypted() -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    token = SecretBox(old).encrypt("JBSWY3DPEHPK3PXP")
    rotating = SecretBox(f"{new},{old}")  # the new key first, the old one kept so existing secrets still work
    assert rotating.decrypt(token) == "JBSWY3DPEHPK3PXP"
    fresh = rotating.reencrypt(token)
    assert SecretBox(new).decrypt(fresh) == "JBSWY3DPEHPK3PXP"  # now the old key can be dropped
    try:
        SecretBox(new).decrypt(token)
    except InvalidToken:
        pass
    else:
        raise AssertionError("the new key alone should not read a secret still encrypted with the old one")


def test_the_audit_log_can_be_exported_as_json_lines_from_a_date(world: World) -> None:
    world.browser().post("/auth/login", json={"email": "someone-who-is-not-here", "password": "wrong wrong wrong"})
    with world.db() as db:  # rows with chosen dates (the database stamps real rows itself)
        db.add_all(
            [
                AuditLog(action="old_event", created_at=datetime(2026, 1, 1, tzinfo=UTC)),
                AuditLog(action="newer_event", created_at=datetime(2026, 6, 1, tzinfo=UTC)),
            ]
        )
        db.commit()
        everything = [json.loads(line) for line in users.export_audit(db)]
        since = [json.loads(line) for line in users.export_audit(db, since=datetime(2026, 3, 1, tzinfo=UTC))]
    assert [r["action"] for r in everything][:2] == ["old_event", "newer_event"]  # oldest first
    assert "old_event" not in [r["action"] for r in since] and "newer_event" in [r["action"] for r in since]
    assert {"id", "at", "user_id", "action", "target_type", "target_id", "ip", "details"} == set(everything[0])
    assert "someone-who-is-not-here" not in json.dumps(everything)  # the typed email never reaches the log
