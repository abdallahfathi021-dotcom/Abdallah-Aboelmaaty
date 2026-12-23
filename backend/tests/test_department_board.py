from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import update

from app.models import Stage
from tests.helpers import create_container, create_shipment, record, set_lane, start_scan

# 1 March 2026, 10:00 at the port (Cairo, UTC+2).
T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
DAY = "2026-03-01"


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def red_container(client, shipment=None) -> str:
    shipment = shipment or create_shipment(client)
    set_lane(client, shipment["id"], "red")
    return create_container(client, shipment_id=shipment["id"])["number"]


def ok(response) -> None:
    assert response.status_code == 201, response.text


def board(client, department: str, **params) -> dict:
    response = client.get(f"/departments/{department}/containers", params={"day": DAY} | params)
    assert response.status_code == 200, response.text
    return response.json()


def test_inspection_board_lists_containers_in_inspection_now(client):
    waiting = red_container(client)
    ok(record(client, waiting, "physical_inspection", "enter", at(0)))

    # Inspected first, then moved on to X-ray: Damietta's order.
    scanned = red_container(client)
    ok(record(client, scanned, "physical_inspection", "enter", at(-1)))
    ok(record(client, scanned, "physical_inspection", "exit", at(1)))
    ok(start_scan(client, scanned, at(2)))

    result = board(client, "customs_inspection")
    assert result["department"]["code"] == "customs_inspection"
    assert [c["container_number"] for c in result["containers"]] == [waiting]
    row = result["containers"][0]
    assert row["stage_code"] == "physical_inspection"
    assert row["lane"] == "red"
    assert row["over_target"] is None  # no target set yet
    assert row["dwell_seconds"] > 0

    (inspection,) = result["stages"]
    assert inspection["stage_code"] == "physical_inspection"
    assert inspection["in_stage_now"] == 1
    assert inspection["entered_on_day"] == 2
    assert inspection["left_on_day"] == 1

    xray = board(client, "customs_xray")
    assert [c["container_number"] for c in xray["containers"]] == [scanned]
    assert [s["stage_code"] for s in xray["stages"]] == ["xray_queue", "xray_scan"]
    assert xray["stages"][1]["entered_on_day"] == 1


def test_containers_are_sorted_longest_wait_first(client):
    newer = create_container(client)["number"]
    older = create_container(client)["number"]
    ok(record(client, newer, "valuation", "enter", at(5)))
    ok(record(client, older, "valuation", "enter", at(1)))

    result = board(client, "customs_valuation")
    numbers = [c["container_number"] for c in result["containers"]]
    assert numbers == [older, newer]
    dwell = [c["dwell_seconds"] for c in result["containers"]]
    assert dwell[0] - dwell[1] == 4 * 3600


def test_filter_by_lane_and_by_shipment(client):
    red_shipment = create_shipment(client)
    red = red_container(client, red_shipment)
    green_shipment = create_shipment(client)
    set_lane(client, green_shipment["id"], "green")
    green = create_container(client, shipment_id=green_shipment["id"])["number"]
    for number in (red, green):
        ok(record(client, number, "valuation", "enter", at(0)))

    by_lane = board(client, "customs_valuation", lane="green")
    assert [c["container_number"] for c in by_lane["containers"]] == [green]
    # Filters apply to the counts too.
    assert by_lane["stages"][0]["in_stage_now"] == 1
    assert by_lane["stages"][0]["entered_on_day"] == 1

    by_shipment = board(client, "customs_valuation", shipment_id=red_shipment["id"])
    assert [c["container_number"] for c in by_shipment["containers"]] == [red]

    everyone = board(client, "customs_valuation")
    assert everyone["total_containers"] == 2


def test_department_with_several_stages_counts_each_stage(client):
    number = create_container(client)["number"]
    ok(record(client, number, "pre_registration", "enter", at(0)))
    ok(record(client, number, "pre_registration", "exit", at(1)))
    ok(record(client, number, "pre_arrival_declaration", "enter", at(2)))

    result = board(client, "customs_pre_arrival")
    assert [s["stage_code"] for s in result["stages"]] == [
        "pre_registration",
        "pre_arrival_declaration",
    ]
    counts = {s["stage_code"]: s for s in result["stages"]}
    assert counts["pre_registration"]["in_stage_now"] == 0
    assert counts["pre_registration"]["left_on_day"] == 1
    assert counts["pre_arrival_declaration"]["in_stage_now"] == 1


def test_counts_use_the_port_day_not_the_utc_day(client):
    number = create_container(client)["number"]
    # 23:30 UTC on 28 Feb is 01:30 on 1 March in Cairo.
    ok(record(client, number, "valuation", "enter", datetime(2026, 2, 28, 23, 30, tzinfo=UTC)))

    assert board(client, "customs_valuation")["stages"][0]["entered_on_day"] == 1
    previous = board(client, "customs_valuation", day="2026-02-28")
    assert previous["stages"][0]["entered_on_day"] == 0
    assert previous["timezone"] == "Africa/Cairo"


def test_day_defaults_to_today_at_the_port(client):
    response = client.get("/departments/customs_valuation/containers")
    assert response.status_code == 200
    today = datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat()
    assert response.json()["day"] == today


def test_over_target_once_the_stage_has_a_target(client, session):
    session.execute(update(Stage).where(Stage.code == "valuation").values(target_minutes=120))
    late = create_container(client)["number"]
    on_time = create_container(client)["number"]
    now = datetime.now(UTC)
    ok(record(client, late, "valuation", "enter", now - timedelta(hours=3)))
    ok(record(client, on_time, "valuation", "enter", now - timedelta(minutes=30)))

    result = client.get("/departments/customs_valuation/containers").json()
    flags = {c["container_number"]: c["over_target"] for c in result["containers"]}
    assert flags == {late: True, on_time: False}
    assert result["stages"][0]["target_minutes"] == 120


def test_containers_that_left_the_port_are_not_listed(client):
    number = create_container(client)["number"]
    ok(record(client, number, "gate_out", "enter", at(0)))
    ok(record(client, number, "gate_out", "exit", at(1)))

    result = board(client, "customs_gate")
    assert result["containers"] == []
    assert result["stages"][0]["left_on_day"] == 1


def test_limit_shortens_the_list_but_not_the_total(client):
    for hour in range(3):
        number = create_container(client)["number"]
        ok(record(client, number, "valuation", "enter", at(hour)))

    result = board(client, "customs_valuation", limit=2)
    assert len(result["containers"]) == 2
    assert result["total_containers"] == 3
    assert result["stages"][0]["in_stage_now"] == 3


def test_unknown_department_is_404(client):
    response = client.get("/departments/no_such_department/containers")
    assert response.status_code == 404


def test_xray_board_shows_queue_and_scan_separately(client):
    def inspected() -> str:
        number = red_container(client)
        ok(record(client, number, "physical_inspection", "enter", at(-1)))
        ok(record(client, number, "physical_inspection", "exit", at(0)))
        return number

    queued, scanning = inspected(), inspected()
    ok(record(client, queued, "xray_queue", "enter", at(1)))
    ok(start_scan(client, scanning, at(2), queued_at=at(1)))

    result = board(client, "customs_xray")
    queue, scan = result["stages"]
    assert (queue["stage_code"], queue["target_minutes"]) == ("xray_queue", None)
    assert (queue["in_stage_now"], queue["entered_on_day"], queue["left_on_day"]) == (1, 2, 1)
    assert (scan["stage_code"], scan["target_minutes"]) == ("xray_scan", 5)
    assert (scan["in_stage_now"], scan["entered_on_day"], scan["left_on_day"]) == (1, 1, 0)

    rows = {c["container_number"]: c for c in result["containers"]}
    # A long wait in the queue is not held against the 5-minute scan target.
    assert (rows[queued]["stage_code"], rows[queued]["over_target"]) == ("xray_queue", None)
    assert (rows[scanning]["stage_code"], rows[scanning]["over_target"]) == ("xray_scan", True)
