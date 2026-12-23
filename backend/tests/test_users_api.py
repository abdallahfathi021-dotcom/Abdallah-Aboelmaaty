import pytest
from sqlalchemy import select

from app.models import AuditEntry


def new_user(client, **overrides):
    body = {
        "username": "test-xray-1",
        "password": "long-enough-password",
        "role": "department",
        "department_code": "customs_xray",
        "full_name": "Synthetic Scanner Operator",
    } | overrides
    return client.post("/users", json=body)


def login(client, username, password="long-enough-password"):
    return client.post("/auth/login", json={"username": username, "password": password})


def test_admin_creates_a_department_user_who_can_log_in(client, anon_client):
    response = new_user(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["department_code"] == "customs_xray"
    assert "password" not in str(body)
    assert login(anon_client, "test-xray-1").status_code == 200
    assert "test-xray-1" in [u["username"] for u in client.get("/users").json()]


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"department_code": None}, 422),
        ({"department_code": "nowhere"}, 422),
        ({"role": "supervisor"}, 422),  # a supervisor has no department
        ({"password": "short"}, 422),
        ({"username": "Has Spaces"}, 422),
    ],
)
def test_bad_accounts_are_refused(client, overrides, status):
    assert new_user(client, **overrides).status_code == status


def test_username_must_be_unique(client):
    assert new_user(client).status_code == 201
    assert new_user(client).status_code == 409


def test_only_admins_manage_users(as_user, anon_client):
    assert anon_client.get("/users").status_code == 401
    supervisor = as_user("supervisor")
    assert supervisor.get("/users").status_code == 403
    assert new_user(supervisor).status_code == 403
    assert as_user("department", "customs_xray").get("/audit-log").status_code == 403


def test_move_a_user_to_another_department_signs_them_out(client, anon_client):
    new_user(client)
    token = login(anon_client, "test-xray-1").json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = client.patch("/users/test-xray-1", json={"department_code": "customs_inspection"})
    assert response.status_code == 200, response.text
    assert response.json()["department_code"] == "customs_inspection"
    assert anon_client.get("/auth/me", headers=headers).status_code == 401


def test_promote_to_supervisor_drops_the_department(client):
    new_user(client)
    response = client.patch("/users/test-xray-1", json={"role": "supervisor"})
    assert response.status_code == 200, response.text
    assert response.json()["department_code"] is None


def test_disable_and_reset_password(client, anon_client):
    new_user(client)
    assert client.patch("/users/test-xray-1", json={"is_active": False}).status_code == 200
    assert login(anon_client, "test-xray-1").status_code == 401

    client.patch("/users/test-xray-1", json={"is_active": True, "password": "another-password-9"})
    assert login(anon_client, "test-xray-1").status_code == 401
    assert login(anon_client, "test-xray-1", "another-password-9").status_code == 200


def test_cannot_send_empty_role_or_status(client):
    new_user(client)
    assert client.patch("/users/test-xray-1", json={"role": None}).status_code == 422
    assert client.patch("/users/test-xray-1", json={"is_active": None}).status_code == 422


def test_admin_cannot_demote_or_disable_themself(client):
    me = client.get("/auth/me").json()["username"]
    assert client.patch(f"/users/{me}", json={"role": "supervisor"}).status_code == 422
    assert client.patch(f"/users/{me}", json={"is_active": False}).status_code == 422
    assert client.patch(f"/users/{me}", json={"full_name": "Synthetic Admin"}).status_code == 200


def test_unknown_user_is_404(client):
    assert client.patch("/users/nobody", json={"full_name": "x"}).status_code == 404


def test_user_changes_are_in_the_audit_log_without_passwords(client, session):
    new_user(client)
    client.patch("/users/test-xray-1", json={"department_code": "customs_inspection"})
    client.patch("/users/test-xray-1", json={"password": "another-password-9"})
    client.patch("/stages/physical_inspection", json={"target_minutes": 480})

    entries = client.get("/audit-log", params={"entity_type": "user"}).json()
    mine = [e for e in entries if e["entity_key"] == "test-xray-1"]
    # Newest first.
    assert [e["action"] for e in mine] == ["update", "update", "create"]
    assert mine[0]["changes"] == {"password": {"old": None, "new": "changed"}}
    assert mine[1]["changes"] == {
        "department": {"old": "customs_xray", "new": "customs_inspection"}
    }
    assert mine[2]["changes"]["role"] == {"old": None, "new": "department"}
    admin = client.get("/auth/me").json()["username"]
    assert {e["username"] for e in mine} == {admin}

    stored = list(session.scalars(select(AuditEntry.changes)))
    assert "another-password-9" not in str(stored)
    assert "long-enough-password" not in str(stored)

    stage = client.get("/audit-log", params={"entity_key": "physical_inspection"}).json()
    assert stage[0]["changes"] == {"target_minutes": {"old": None, "new": 480}}
