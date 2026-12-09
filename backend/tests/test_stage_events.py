from datetime import UTC, datetime, timedelta

from tests.helpers import (
    create_container,
    create_shipment,
    new_container_number,
    record,
    set_lane,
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
