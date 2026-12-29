from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import StageEvent
from tests.helpers import create_container, create_shipment, record, set_lane, start_scan

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
HOUR = 3600


def at(h: float) -> datetime:
    return T0 + timedelta(hours=h)


def test_timeline_of_a_red_lane_container_through_gate_out(client):
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    number = create_container(client, shipment_id=shipment["id"])["number"]

    path = [
        ("discharge_and_yard", 0, 20),
        ("physical_inspection", 24, 27),  # 4 h waiting before inspection
        ("xray_queue", 28, 28.5),  # inspection comes before X-ray at Damietta
        ("xray_scan", 28.5, 29),
        ("agency_review", 29, 53),
        ("valuation", 30, 34),  # in parallel with agency review
        ("duty_payment", 53, 54),
        ("customs_release", 54, 55),
        ("gate_out", 60, 61),  # 5 h waiting after release
    ]
    for stage, start, end in path:
        assert record(client, number, stage, "enter", at(start)).status_code == 201
        assert record(client, number, stage, "exit", at(end)).status_code == 201

    timeline = client.get(f"/containers/{number}/timeline").json()
    assert timeline["lane"] == "red"
    assert timeline["completed_at"] is not None
    assert timeline["current"] == []
    assert timeline["elapsed_seconds"] == 61 * HOUR
    # Gaps: 20-24, 27-28 and 55-60.
    assert timeline["waiting_seconds"] == 10 * HOUR

    totals = {t["stage_code"]: t["total_seconds"] for t in timeline["stage_totals"]}
    assert totals["agency_review"] == 24 * HOUR
    assert totals["valuation"] == 4 * HOUR
    # Totals come back in path order.
    assert [t["stage_code"] for t in timeline["stage_totals"]] == [s for s, _, _ in path]


def test_timeline_shows_where_the_container_is_now(client):
    number = create_container(client)["number"]
    record(client, number, "discharge_and_yard", "enter", at(0))
    record(client, number, "discharge_and_yard", "exit", at(2))
    record(client, number, "valuation", "enter", at(3))

    timeline = client.get(f"/containers/{number}/timeline").json()
    assert timeline["completed_at"] is None
    (current,) = timeline["current"]
    assert current["stage_code"] == "valuation"
    assert current["department_code"] == "customs_valuation"
    assert current["is_open"] is True
    # Still open, so it is measured up to now.
    assert current["dwell_seconds"] > 3 * HOUR


def test_timeline_of_a_container_with_no_events(client):
    number = create_container(client)["number"]
    timeline = client.get(f"/containers/{number}/timeline").json()
    assert timeline["visits"] == []
    assert timeline["elapsed_seconds"] == 0
    assert timeline["lane"] is None


def test_timeline_shows_the_xray_endorsement_and_holds(client):
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    number = create_container(client, shipment_id=shipment["id"])["number"]
    papers = {"report_number": "TEST-RPT-0003", "memo_number": "TEST-MEMO-0003"}
    for response in [
        record(client, number, "physical_inspection", "enter", at(0)),
        record(client, number, "physical_inspection", "exit", at(1)),
        start_scan(client, number, at(2)),
        record(client, number, "xray_scan", "exit", at(3), outcome="suspicion", **papers),
    ]:
        assert response.status_code == 201, response.text

    timeline = client.get(f"/containers/{number}/timeline").json()
    assert timeline["xray_endorsement"] == "suspicion"
    assert timeline["return_inspection_pending"] == "suspicion"
    [hold] = timeline["holds"]
    assert hold["status"] == "open"
    assert hold["report_number"] == "TEST-RPT-0003"
    scan = next(v for v in timeline["visits"] if v["stage_code"] == "xray_scan")
    assert scan["outcome"] == "suspicion"

    assert record(client, number, "physical_inspection", "enter", at(4)).status_code == 201
    timeline = client.get(f"/containers/{number}/timeline").json()
    inspections = [v for v in timeline["visits"] if v["stage_code"] == "physical_inspection"]
    assert [v["after_xray"] for v in inspections] == [None, "suspicion"]
    # Back in inspection but not finished: release still waits.
    assert timeline["return_inspection_pending"] == "suspicion"


def test_timeline_names_who_recorded_each_entry_and_exit(client, as_user, session):
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    number = create_container(client, shipment_id=shipment["id"])["number"]
    inspection = as_user("department", "customs_inspection")
    xray = as_user("department", "customs_xray")
    assert record(inspection, number, "physical_inspection", "enter", at(1)).is_success
    assert record(inspection, number, "physical_inspection", "exit", at(3)).is_success
    assert start_scan(xray, number, at(5), queued_at=at(4)).is_success

    # As if the inspection entry were from before logins existed.
    entry = session.scalar(select(StageEvent).order_by(StageEvent.id).limit(1))
    entry.recorded_by = None
    session.commit()

    names = {c: c.get("/auth/me").json()["username"] for c in (inspection, xray)}
    timeline = inspection.get(f"/containers/{number}/timeline").json()
    assert [(v["stage_code"], v["entered_by"], v["exited_by"]) for v in timeline["visits"]] == [
        ("physical_inspection", None, names[inspection]),
        # Starting the scan also ended the wait in the queue.
        ("xray_queue", names[xray], names[xray]),
        ("xray_scan", names[xray], None),
    ]
    assert timeline["current"][0]["entered_by"] == names[xray]
