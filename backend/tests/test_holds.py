"""X-ray suspicion holds. Report, memo and names are synthetic."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers import create_container, create_shipment, record, set_lane, start_scan

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
PAPERS = {"report_number": "TEST-RPT-0001", "memo_number": "TEST-MEMO-0001"}
SIGNATURES = {
    "committee_head": "Test Head A",
    "committee_members": ["Test Member B", "Test Member C"],
}


def at(h: float) -> datetime:
    return T0 + timedelta(hours=h)


def ok(response):
    assert response.is_success, response.text
    return response.json()


@pytest.fixture
def scanned(client) -> str:
    """A red-lane container inspected and scanned, waiting for its endorsement."""
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    number = create_container(client, shipment_id=shipment["id"])["number"]
    ok(record(client, number, "physical_inspection", "enter", at(0)))
    ok(record(client, number, "physical_inspection", "exit", at(2)))
    ok(start_scan(client, number, at(3)))
    return number


def suspicion(client, number: str):
    return record(client, number, "xray_scan", "exit", at(4), outcome="suspicion", **PAPERS)


def close(client, hold_id: int, h: float, **overrides):
    body = {"closed_at": at(h).isoformat(), **SIGNATURES} | overrides
    return client.post(f"/holds/{hold_id}/close", json=body)


def test_suspicion_needs_report_and_memo(client, scanned):
    response = record(client, scanned, "xray_scan", "exit", at(4), outcome="suspicion")
    assert response.status_code == 422
    response = record(
        client, scanned, "xray_scan", "exit", at(4), outcome="suspicion", report_number="R1"
    )
    assert response.status_code == 422


def test_report_and_memo_only_go_with_a_suspicion(client, scanned):
    response = record(client, scanned, "xray_scan", "exit", at(4), outcome="densities", **PAPERS)
    assert response.status_code == 422
    assert client.get(f"/containers/{scanned}/holds").json() == []


def test_suspicion_opens_a_hold(as_user, client, scanned):
    xray = as_user("department", "customs_xray")
    ok(record(xray, scanned, "xray_scan", "exit", at(4), outcome="suspicion", **PAPERS))

    [hold] = client.get(f"/containers/{scanned}/holds").json()
    assert hold["reason"] == "xray_suspicion"
    assert hold["status"] == "open"
    assert hold["report_number"] == "TEST-RPT-0001"
    assert hold["memo_number"] == "TEST-MEMO-0001"
    assert hold["raised_at"] == at(4).isoformat().replace("+00:00", "Z")
    assert hold["raised_department_code"] == "customs_xray"
    assert hold["raised_by"] is not None
    assert hold["closed_at"] is None

    assert [h["id"] for h in client.get("/holds").json()] == [hold["id"]]
    assert client.get("/holds?status=closed").json() == []


def test_open_hold_blocks_release_until_closed(client, scanned):
    ok(suspicion(client, scanned))
    [hold] = client.get(f"/containers/{scanned}/holds").json()

    # Closing needs the container back in inspection and opened in the yard.
    response = close(client, hold["id"], 5)
    assert response.status_code == 409
    assert "back to physical inspection" in response.json()["detail"]

    ok(record(client, scanned, "physical_inspection", "enter", at(6)))
    ok(record(client, scanned, "physical_inspection", "exit", at(8), outcome="no_violation_found"))
    response = record(client, scanned, "customs_release", "enter", at(9))
    assert response.status_code == 409
    assert "open hold" in response.json()["detail"]

    closed = ok(close(client, hold["id"], 8.5, notes="Synthetic case, nothing found"))
    assert closed["status"] == "closed"
    assert closed["committee_head"] == "Test Head A"
    assert closed["movement_officer"] is None
    assert closed["committee_members"] == ["Test Member B", "Test Member C"]
    assert closed["closed_by"] is not None

    ok(record(client, scanned, "customs_release", "enter", at(9)))
    assert client.get("/holds").json() == []
    assert len(client.get("/holds?status=closed").json()) == 1


def test_a_hold_closes_once(client, scanned):
    ok(suspicion(client, scanned))
    ok(record(client, scanned, "physical_inspection", "enter", at(6)))
    [hold] = client.get(f"/containers/{scanned}/holds").json()
    ok(close(client, hold["id"], 7))
    response = close(client, hold["id"], 7)
    assert response.status_code == 409
    assert "already closed" in response.json()["detail"]


def test_closing_time_is_checked(client, scanned):
    ok(suspicion(client, scanned))
    ok(record(client, scanned, "physical_inspection", "enter", at(6)))
    [hold] = client.get(f"/containers/{scanned}/holds").json()
    # Before the container was brought back to inspection.
    assert close(client, hold["id"], 5).status_code == 409
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert close(client, hold["id"], 7, closed_at=future).status_code == 409


@pytest.mark.parametrize(
    "overrides",
    [
        {"committee_head": "  "},
        {"committee_head": None},
        {"committee_members": []},
        {"committee_members": ["Test Member B", ""]},
    ],
)
def test_closing_needs_the_signatures(client, scanned, overrides):
    ok(suspicion(client, scanned))
    ok(record(client, scanned, "physical_inspection", "enter", at(6)))
    [hold] = client.get(f"/containers/{scanned}/holds").json()
    assert close(client, hold["id"], 7, **overrides).status_code == 422


def test_who_may_close_a_hold(as_user, client, scanned):
    ok(suspicion(client, scanned))
    ok(record(client, scanned, "physical_inspection", "enter", at(6)))
    [hold] = client.get(f"/containers/{scanned}/holds").json()

    # Neither the inspection unit nor a supervisor decides; the committee does.
    for user in [
        as_user("department", "customs_xray"),
        as_user("department", "customs_inspection"),
        as_user("supervisor"),
    ]:
        assert close(user, hold["id"], 7).status_code == 403
    committee = as_user("committee")
    closed = ok(close(committee, hold["id"], 7))
    assert closed["closed_by"] == committee.get("/auth/me").json()["username"]


def test_the_committee_only_lifts_holds(as_user, scanned):
    committee = as_user("committee")
    assert committee.get(f"/containers/{scanned}/timeline").status_code == 200
    assert committee.get("/holds").status_code == 200
    assert record(committee, scanned, "xray_scan", "exit", at(4)).status_code == 403
    assert committee.get("/kpis/release-times").status_code == 403
    assert committee.get("/alerts").status_code == 403


def test_unknown_hold_is_404(client):
    assert close(client, 999_999, 1).status_code == 404
