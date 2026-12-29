from datetime import UTC, datetime, timedelta

from tests.helpers import (
    create_container,
    create_shipment,
    new_container_number,
    record,
    set_lane,
    start_scan,
)

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def hours(h: float) -> datetime:
    return T0 + timedelta(hours=h)


def test_record_enter_and_exit(client):
    number = create_container(client)["number"]
    response = record(client, number, "discharge_and_yard", "enter", hours(0))
    assert response.status_code == 201, response.text
    event = response.json()
    assert event["stage_code"] == "discharge_and_yard"
    assert event["department_code"] == "terminal_operator"

    response = record(client, number, "discharge_and_yard", "exit", hours(5), outcome="moved")
    assert response.status_code == 201

    events = client.get(f"/containers/{number}/events").json()
    assert [(e["stage_code"], e["event_type"]) for e in events] == [
        ("discharge_and_yard", "enter"),
        ("discharge_and_yard", "exit"),
    ]
    assert events[1]["outcome"] == "moved"


def test_unknown_stage_is_rejected(client):
    number = create_container(client)["number"]
    response = record(client, number, "teleport", "enter", hours(0))
    assert response.status_code == 422


def test_inconsistent_event_is_a_conflict(client):
    number = create_container(client)["number"]
    response = record(client, number, "valuation", "exit", hours(0))
    assert response.status_code == 409
    assert "not in this stage" in response.json()["detail"]


def test_xray_rejected_for_green_lane_container(client):
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "green")
    number = create_container(client, shipment_id=shipment["id"])["number"]
    response = record(client, number, "xray_scan", "enter", hours(0))
    assert response.status_code == 409
    assert "red lane" in response.json()["detail"]


def test_strictest_lane_governs_the_container(client):
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "green")
    set_lane(client, shipment["id"], "red")
    number = create_container(client, shipment_id=shipment["id"])["number"]
    assert record(client, number, "physical_inspection", "enter", hours(0)).status_code == 201


def test_event_time_needs_a_timezone(client):
    number = create_container(client)["number"]
    response = client.post(
        f"/containers/{number}/events",
        json={
            "stage_code": "valuation",
            "event_type": "enter",
            "occurred_at": "2026-03-01T08:00:00",
        },
    )
    assert response.status_code == 422


def test_events_for_unknown_container_are_404(client):
    response = record(client, new_container_number(), "valuation", "enter", hours(0))
    assert response.status_code == 404


def red_container(client) -> str:
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    return create_container(client, shipment_id=shipment["id"])["number"]


def test_xray_before_inspection_is_a_conflict(client):
    number = red_container(client)
    response = record(client, number, "xray_scan", "enter", hours(0))
    assert response.status_code == 409
    assert "physical inspection first" in response.json()["detail"]


def test_xray_exit_records_the_endorsement(client):
    number = red_container(client)
    assert record(client, number, "physical_inspection", "enter", hours(0)).status_code == 201
    assert record(client, number, "physical_inspection", "exit", hours(1)).status_code == 201
    assert start_scan(client, number, hours(2)).status_code == 201

    response = record(client, number, "xray_scan", "exit", hours(3), outcome=None)
    assert response.status_code == 409
    assert "endorsement" in response.json()["detail"]

    response = record(client, number, "xray_scan", "exit", hours(3), outcome="densities")
    assert response.status_code == 201
    assert response.json()["outcome"] == "densities"

    # Densities: back to inspection before release.
    response = record(client, number, "customs_release", "enter", hours(4))
    assert response.status_code == 409
    assert "back to physical inspection" in response.json()["detail"]
    assert record(client, number, "physical_inspection", "enter", hours(4)).status_code == 201
    assert (
        record(
            client, number, "physical_inspection", "exit", hours(5), outcome="no_violation_found"
        ).status_code
        == 201
    )
    assert record(client, number, "customs_release", "enter", hours(6)).status_code == 201


def test_starting_the_scan_records_the_end_of_the_queue(client, as_user):
    number = red_container(client)
    record(client, number, "physical_inspection", "enter", hours(0))
    record(client, number, "physical_inspection", "exit", hours(1))
    xray = as_user("department", "customs_xray")
    assert start_scan(xray, number, hours(3), queued_at=hours(2)).status_code == 201

    events = client.get(f"/containers/{number}/events").json()[2:]
    assert [(e["stage_code"], e["event_type"]) for e in events] == [
        ("xray_queue", "enter"),
        ("xray_queue", "exit"),
        ("xray_scan", "enter"),
    ]
    assert events[1]["occurred_at"] == events[2]["occurred_at"]
    assert (
        events[1]["recorded_by"]
        == events[2]["recorded_by"]
        == xray.get("/auth/me").json()["username"]
    )


def test_scan_without_a_queue_entry_is_a_conflict(client):
    number = red_container(client)
    record(client, number, "physical_inspection", "enter", hours(0))
    record(client, number, "physical_inspection", "exit", hours(1))
    response = record(client, number, "xray_scan", "enter", hours(2))
    assert response.status_code == 409
    assert "queue entry first" in response.json()["detail"]
    assert len(client.get(f"/containers/{number}/events").json()) == 2


def test_a_container_can_leave_the_queue_without_a_scan(client):
    number = red_container(client)
    record(client, number, "physical_inspection", "enter", hours(0))
    record(client, number, "physical_inspection", "exit", hours(1))
    assert record(client, number, "xray_queue", "enter", hours(2)).status_code == 201
    # The scanner is down, for example. No endorsement is needed: nothing was scanned.
    assert record(client, number, "xray_queue", "exit", hours(3)).status_code == 201
    assert start_scan(client, number, hours(5), queued_at=hours(4)).status_code == 201
