"""Who may do what.

Department users record events only for their own department's stages but
read every container's full path. Supervisors read alerts and reports.
Admins manage stage targets (and users, see test_users_api.py).
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import AuditEntry
from tests.helpers import create_container, create_shipment, record, set_lane, start_scan

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def hours(h: float) -> datetime:
    return T0 + timedelta(hours=h)


@pytest.fixture
def red_container(client):
    """A synthetic red-lane container, set up by the admin client."""
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    return create_container(client, shipment_id=shipment["id"])["number"]


def test_department_records_its_own_stage_and_is_named_as_author(as_user, red_container):
    terminal = as_user("department", "terminal_operator")
    response = record(terminal, red_container, "discharge_and_yard", "enter", hours(0))
    assert response.status_code == 201, response.text
    assert response.json()["recorded_by"] == terminal.get("/auth/me").json()["username"]

    events = terminal.get(f"/containers/{red_container}/events").json()
    assert events[0]["recorded_by"] == response.json()["recorded_by"]


def test_department_cannot_record_another_departments_stage(as_user, red_container):
    xray = as_user("department", "customs_xray")
    response = record(xray, red_container, "physical_inspection", "enter", hours(1))
    assert response.status_code == 403
    assert "belongs to another department" in response.json()["detail"]


def test_inspection_and_xray_are_recorded_by_their_own_departments(as_user, red_container):
    # Damietta order: physical inspection, then the X-ray scan, each by its own unit.
    inspection = as_user("department", "customs_inspection")
    xray = as_user("department", "customs_xray")
    assert record(inspection, red_container, "physical_inspection", "enter", hours(1)).is_success
    assert record(inspection, red_container, "physical_inspection", "exit", hours(3)).is_success
    assert start_scan(xray, red_container, hours(4)).is_success
    assert record(xray, red_container, "xray_scan", "exit", hours(5)).is_success
    assert record(inspection, red_container, "xray_queue", "enter", hours(6)).status_code == 403

    timeline = inspection.get(f"/containers/{red_container}/timeline").json()
    assert [v["stage_code"] for v in timeline["visits"]] == [
        "physical_inspection",
        "xray_queue",
        "xray_scan",
    ]


@pytest.mark.parametrize("role", ["supervisor"])
def test_supervisor_cannot_record_events(as_user, red_container, role):
    supervisor = as_user(role)
    assert record(supervisor, red_container, "gate_out", "enter", hours(1)).status_code == 403


def test_recording_needs_a_login(anon_client, red_container):
    response = record(anon_client, red_container, "discharge_and_yard", "enter", hours(0))
    assert response.status_code == 401


def test_writes_need_a_login(anon_client):
    assert anon_client.post("/shipments", json={"bill_of_lading": "TESTBLANON"}).status_code == 401
    assert anon_client.post("/containers", json={"number": "ZZZU0000010"}).status_code == 401
    assert anon_client.patch("/stages/xray_scan", json={"target_minutes": 240}).status_code == 401


# Besides the API docs, the only endpoints that answer someone who is not signed in.
OPEN_ENDPOINTS = {("GET", "/health"), ("POST", "/auth/login")}


def test_every_other_endpoint_needs_a_login(anon_client):
    # From the API schema, so an endpoint added later is checked too.
    paths = anon_client.get("/openapi.json").json()["paths"]
    endpoints = {(method.upper(), path) for path, item in paths.items() for method in item}
    assert endpoints > OPEN_ENDPOINTS
    answered = {
        (method, path)
        for method, path in endpoints - OPEN_ENDPOINTS
        if anon_client.request(method, path.replace("{", "").replace("}", "")).status_code != 401
    }
    assert answered == set()


@pytest.mark.parametrize(
    ("role", "department"),
    [("department", "port_authority"), ("supervisor", None), ("admin", None)],
)
def test_any_role_reads_the_whole_path(as_user, red_container, role, department):
    user = as_user(role, department)
    for path in (
        "/stages",
        "/departments",
        "/containers",
        f"/containers/{red_container}/events",
        f"/containers/{red_container}/timeline",
        "/departments/customs_xray/containers",
        "/holds",
        "/agency-reviews",
    ):
        assert user.get(path).status_code == 200, path


def test_department_users_register_shipments_and_containers(as_user):
    terminal = as_user("department", "terminal_operator")
    shipment = create_shipment(terminal)
    create_container(terminal, shipment_id=shipment["id"])
    supervisor = as_user("supervisor")
    assert supervisor.post("/shipments", json={"bill_of_lading": "TESTBLSUP"}).status_code == 403


def test_only_risk_management_or_admin_sets_the_lane(client, as_user):
    shipment = create_shipment(client)
    declaration = client.post(
        f"/shipments/{shipment['id']}/declarations", json={"number": "TESTDECLPERM1"}
    ).json()
    path = f"/declarations/{declaration['id']}/lane"

    terminal = as_user("department", "terminal_operator")
    assert terminal.patch(path, json={"lane": "green"}).status_code == 403
    assert as_user("supervisor").patch(path, json={"lane": "green"}).status_code == 403
    risk = as_user("department", "customs_risk")
    response = risk.patch(path, json={"lane": "red"})
    assert response.status_code == 200
    assert response.json()["lane"] == "red"


def test_only_admins_set_stage_targets_and_changes_are_audited(client, as_user, session):
    assert (
        as_user("supervisor").patch("/stages/xray_scan", json={"target_minutes": 240}).status_code
        == 403
    )
    dept = as_user("department", "customs_xray")
    assert dept.patch("/stages/xray_scan", json={"target_minutes": 240}).status_code == 403

    assert client.patch("/stages/xray_scan", json={"target_minutes": 240}).status_code == 200
    assert client.patch("/stages/xray_scan", json={"target_minutes": 240}).status_code == 200
    assert client.patch("/stages/xray_scan", json={"target_minutes": None}).status_code == 200

    entries = list(
        session.scalars(
            select(AuditEntry)
            .where(AuditEntry.entity_type == "stage", AuditEntry.entity_key == "xray_scan")
            .order_by(AuditEntry.id)
        )
    )
    # Setting the same value again is not a change.
    assert [e.changes for e in entries] == [
        {"target_minutes": {"old": 5, "new": 240}},
        {"target_minutes": {"old": 240, "new": None}},
    ]
    admin = client.get("/auth/me").json()["username"]
    assert {e.username for e in entries} == {admin}


def test_kpis_are_for_supervisors_and_admins(client, as_user, anon_client):
    assert anon_client.get("/kpis/release-times").status_code == 401
    assert as_user("department", "customs_xray").get("/kpis/release-times").status_code == 403
    assert as_user("department", "customs_xray").get("/kpis/release-times.csv").status_code == 403
    assert as_user("supervisor").get("/kpis/release-times").status_code == 200
    assert client.get("/kpis/release-times").status_code == 200


def test_alerts_need_a_login_and_departments_see_only_their_own(as_user, anon_client):
    assert anon_client.get("/alerts").status_code == 401
    assert as_user("supervisor").get("/alerts?department=customs_xray").status_code == 200

    xray = as_user("department", "customs_xray")
    assert xray.get("/alerts").status_code == 200
    assert xray.get("/alerts?department=customs_xray").status_code == 200
    response = xray.get("/alerts?department=customs_inspection")
    assert response.status_code == 403
