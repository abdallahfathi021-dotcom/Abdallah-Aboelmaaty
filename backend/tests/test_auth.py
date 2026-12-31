import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app import create_user as create_user_cli
from app.auth import (
    KEEP_ENDED_TOKENS,
    delete_ended_tokens,
    hash_password,
    issue_token,
    token_hash,
    verify_password,
)
from app.models import AccessToken, AuditEntry, User, UserRole
from tests.conftest import TEST_PASSWORD


def test_password_hash_round_trip():
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$")
    assert "correct horse" not in stored
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong horse battery", stored)
    assert not verify_password("anything", "not-a-hash")


def test_same_password_gets_a_different_salt():
    assert hash_password("same password") != hash_password("same password")


def login(client, username, password=TEST_PASSWORD):
    return client.post("/auth/login", json={"username": username, "password": password})


def test_login_returns_a_token_that_signs_requests_in(anon_client, make_user):
    user, _ = make_user(UserRole.DEPARTMENT, "customs_xray", full_name="Test Inspector")
    response = login(anon_client, user.username)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["department_code"] == "customs_xray"

    me = anon_client.get(
        "/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    ).json()
    assert me["username"] == user.username
    assert me["role"] == "department"
    assert me["full_name"] == "Test Inspector"


@pytest.mark.parametrize("password", ["wrong-password-1", ""])
def test_login_refuses_a_wrong_password(anon_client, make_user, password):
    user, _ = make_user()
    assert login(anon_client, user.username, password).status_code in (401, 422)


def test_login_refuses_an_unknown_user(anon_client):
    response = login(anon_client, "nobody-here")
    assert response.status_code == 401
    assert "wrong username or password" in response.json()["detail"]


def test_disabled_user_cannot_log_in_and_existing_tokens_stop(anon_client, make_user, session):
    user, headers = make_user()
    user.is_active = False
    session.commit()
    assert login(anon_client, user.username).status_code == 401
    assert anon_client.get("/auth/me", headers=headers).status_code == 401


def test_me_needs_a_token(anon_client):
    response = anon_client.get("/auth/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    bad = anon_client.get("/auth/me", headers={"Authorization": "Bearer not-a-token"})
    assert bad.status_code == 401


def test_logout_revokes_only_that_token(anon_client, make_user, session):
    user, headers = make_user()
    other, _ = issue_token(session, user, timedelta(hours=1))
    session.commit()
    assert anon_client.post("/auth/logout", headers=headers).status_code == 204
    assert anon_client.get("/auth/me", headers=headers).status_code == 401
    still = anon_client.get("/auth/me", headers={"Authorization": f"Bearer {other}"})
    assert still.status_code == 200


def test_expired_token_is_refused(anon_client, make_user, session):
    user, _ = make_user()
    token, row = issue_token(session, user, timedelta(hours=1))
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()
    response = anon_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_token_is_stored_hashed(anon_client, make_user, session):
    user, _ = make_user()
    token = login(anon_client, user.username).json()["access_token"]
    query = select(AccessToken.token_hash).where(AccessToken.user_id == user.id)
    stored = list(session.scalars(query))
    assert stored
    assert token not in stored
    assert token_hash(token) in stored


def test_long_ended_tokens_are_deleted_and_the_others_kept(make_user, session):
    user, _ = make_user()
    now = datetime.now(UTC)
    day = timedelta(days=1)
    long_ago = now - KEEP_ENDED_TOKENS - day
    recently = now - KEEP_ENDED_TOKENS + day

    def token(expires_at, revoked_at=None) -> str:
        plain, row = issue_token(session, user, timedelta(0))
        row.expires_at, row.revoked_at = expires_at, revoked_at
        session.flush()
        return token_hash(plain)

    kept = {
        "valid": token(now + day),
        "expired recently": token(recently),
        "revoked recently": token(now + day, revoked_at=recently),
    }
    token(long_ago)
    # Signed out long ago, though the token would still be running.
    token(now + day, revoked_at=long_ago)
    token(long_ago, revoked_at=long_ago - day)

    assert delete_ended_tokens(session, now) == 3
    left = set(session.scalars(select(AccessToken.token_hash)))
    assert set(kept.values()) <= left
    assert len(left) == len(kept) + 1  # and the one make_user signed in with

    assert delete_ended_tokens(session, now) == 0


def test_deleting_ended_tokens_signs_nobody_out(anon_client, make_user, session):
    user, _ = make_user()
    body = login(anon_client, user.username).json()
    delete_ended_tokens(session, datetime.now(UTC))
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert anon_client.get("/auth/me", headers=headers).status_code == 200


@pytest.fixture
def cli_session(session, monkeypatch):
    monkeypatch.setattr(create_user_cli, "SessionLocal", lambda: session)
    return session


def test_command_line_creates_the_first_admin(cli_session, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("first-admin-password\n"))
    code = create_user_cli.main(["first-admin", "--role", "admin", "--password-stdin"])
    assert code == 0
    assert "created admin user 'first-admin'" in capsys.readouterr().out

    user = cli_session.scalar(select(User).where(User.username == "first-admin"))
    assert user.role is UserRole.ADMIN
    assert verify_password("first-admin-password", user.password_hash)
    entry = cli_session.scalar(select(AuditEntry).where(AuditEntry.entity_key == "first-admin"))
    assert entry.user_id is None
    assert entry.action == "create"
    assert "password" not in str(entry.changes)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["x-user", "--role", "department"], "needs a department"),
        (["x-user", "--role", "department", "--department", "nope"], "unknown department"),
        (["x-user", "--role", "admin", "--department", "customs_xray"], "only department users"),
    ],
)
def test_command_line_refuses_bad_accounts(cli_session, monkeypatch, capsys, args, message):
    monkeypatch.setattr("sys.stdin", io.StringIO("long-enough-password\n"))
    assert create_user_cli.main([*args, "--password-stdin"]) == 1
    assert message in capsys.readouterr().err


def test_command_line_refuses_a_short_password(cli_session, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    assert create_user_cli.main(["y-user", "--role", "admin", "--password-stdin"]) == 1
    assert "at least 10 characters" in capsys.readouterr().err
