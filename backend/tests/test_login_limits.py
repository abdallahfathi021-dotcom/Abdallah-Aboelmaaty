import re
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.config import get_settings
from app.login_limits import address_key, hold_username, username_key
from app.models import LoginFailure
from tests.conftest import TEST_PASSWORD

WRONG = "wrong-password-1"


def login(client, username, password=TEST_PASSWORD):
    return client.post("/auth/login", json={"username": username, "password": password})


def fail(client, username, times):
    for _ in range(times):
        assert login(client, username, WRONG).status_code == 401


def age(session, **delta):
    """Make every failure so far older, instead of waiting."""
    values = {"occurred_at": LoginFailure.occurred_at - timedelta(**delta)}
    session.execute(update(LoginFailure).values(values))
    session.commit()


@pytest.fixture
def limits(monkeypatch):
    """Change login settings for one test."""

    def set_limits(**values):
        for name, value in values.items():
            monkeypatch.setattr(get_settings(), name, value)

    return set_limits


def test_username_is_locked_after_five_failures_and_unlocked_after_the_wait(
    anon_client, make_user, session
):
    user, _ = make_user()
    fail(anon_client, user.username, 5)

    refused = login(anon_client, user.username)  # with the right password
    assert refused.status_code == 429
    assert "too many failed logins" in refused.json()["detail"]
    assert 590 <= int(refused.headers["retry-after"]) <= 600

    age(session, minutes=9)
    refused = login(anon_client, user.username)
    assert refused.status_code == 429
    assert 50 <= int(refused.headers["retry-after"]) <= 60

    age(session, minutes=1)
    assert login(anon_client, user.username).status_code == 200


def test_trying_during_the_wait_does_not_make_it_longer(anon_client, make_user, session):
    user, _ = make_user()
    fail(anon_client, user.username, 5)
    age(session, minutes=9)
    for _ in range(10):
        assert login(anon_client, user.username, WRONG).status_code == 429
    age(session, minutes=1)
    assert login(anon_client, user.username).status_code == 200


def test_successful_login_starts_the_count_again(anon_client, make_user):
    user, _ = make_user()
    fail(anon_client, user.username, 4)
    assert login(anon_client, user.username).status_code == 200
    fail(anon_client, user.username, 4)
    assert login(anon_client, user.username).status_code == 200


def test_other_users_are_not_locked(anon_client, make_user):
    locked, _ = make_user()
    other, _ = make_user()
    fail(anon_client, locked.username, 5)
    assert login(anon_client, locked.username).status_code == 429
    assert login(anon_client, other.username).status_code == 200


def test_lock_does_not_end_logins_that_are_already_open(anon_client, make_user):
    user, headers = make_user()
    fail(anon_client, user.username, 5)
    assert anon_client.get("/auth/me", headers=headers).status_code == 200


def test_unknown_username_is_locked_like_a_real_one(anon_client):
    fail(anon_client, "nobody-here", 5)
    assert login(anon_client, "nobody-here", WRONG).status_code == 429


def test_new_password_from_an_admin_unlocks_the_account(client, anon_client, make_user):
    user, _ = make_user()
    fail(anon_client, user.username, 5)
    changed = client.patch(f"/users/{user.username}", json={"password": "another-password-1"})
    assert changed.status_code == 200
    assert login(anon_client, user.username, "another-password-1").status_code == 200


def test_address_is_locked_after_failures_on_many_usernames(anon_client, make_user, limits):
    limits(login_max_failures_per_address=6)
    user, _ = make_user()
    for number in range(5):
        fail(anon_client, f"guess-{number}", 1)
    # Signing in to one's own account does not buy more guesses at others.
    assert login(anon_client, user.username).status_code == 200
    fail(anon_client, "guess-5", 1)
    assert login(anon_client, user.username).status_code == 429


def test_address_limit_can_be_turned_off(anon_client, make_user, limits):
    limits(login_max_failures_per_address=0)
    user, _ = make_user()
    for number in range(8):
        fail(anon_client, f"guess-{number}", 1)
    assert login(anon_client, user.username).status_code == 200


@pytest.mark.parametrize(
    ("host", "key"),
    [
        ("192.0.2.7", "192.0.2.7"),
        ("::ffff:192.0.2.7", "192.0.2.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),
        ("testclient", "testclient"),
        (None, None),
    ],
)
def test_address_key(host, key):
    assert address_key(host) == key


def test_logins_with_one_username_are_checked_one_at_a_time(session, engine):
    hold_username(session, "test-user")
    key = int.from_bytes(bytes.fromhex(username_key("test-user"))[:8], signed=True)
    other_key = int.from_bytes(bytes.fromhex(username_key("other-user"))[:8], signed=True)
    with engine.connect() as other:
        assert other.scalar(select(func.pg_try_advisory_xact_lock(key))) is False
        assert other.scalar(select(func.pg_try_advisory_xact_lock(other_key))) is True


def test_admin_sees_failed_logins(client, anon_client, make_user, session):
    user, _ = make_user()
    fail(anon_client, user.username, 1)
    fail(anon_client, "typed-by-mistake", 1)

    rows = client.get("/login-failures").json()
    assert [row["username"] for row in rows] == [None, user.username]
    assert {row["client_address"] for row in rows} == {"testclient"}
    # Neither the password nor an unknown username, which may be one.
    assert not re.search("typed-by-mistake|wrong-password", str(rows))

    def usernames(**params):
        return [r["username"] for r in client.get("/login-failures", params=params).json()]

    assert usernames(username=user.username) == [user.username]
    assert usernames(client_address="192.0.2.1") == []
    assert usernames(limit=1, offset=1) == [user.username]


@pytest.mark.parametrize(
    ("role", "department"), [("supervisor", None), ("department", "customs_xray")]
)
def test_only_admins_see_failed_logins(as_user, role, department):
    assert as_user(role, department).get("/login-failures").status_code == 403


def test_old_failures_are_cleaned_up(anon_client, make_user, session):
    user, _ = make_user()
    fail(anon_client, "nobody-here", 1)
    fail(anon_client, user.username, 1)
    age(session, minutes=11)
    fail(anon_client, user.username, 1)
    # The unknown username cannot be recognised any more.
    keys = session.scalars(select(LoginFailure.username_key).order_by(LoginFailure.id)).all()
    assert keys == [None, username_key(user.username), username_key(user.username)]

    age(session, days=91)
    fail(anon_client, user.username, 1)
    assert session.scalar(select(func.count()).select_from(LoginFailure)) == 1
