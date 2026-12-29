from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers import create_container, create_shipment, record, set_lane, start_scan

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def new_container(client, lane: str | None) -> str:
    shipment = create_shipment(client)
    if lane:
        set_lane(client, shipment["id"], lane)
    return create_container(client, shipment_id=shipment["id"])["number"]


def ok(response) -> None:
    assert response.status_code == 201, response.text


def visit(client, number, stage, start, end=None, **exit_fields) -> None:
    ok(record(client, number, stage, "enter", at(start)))
    if end is not None:
        ok(record(client, number, stage, "exit", at(end), **exit_fields))


def code(stage: dict | None) -> str | None:
    return stage and stage["code"]


def on_timeline(client, number) -> tuple[str | None, str | None]:
    body = client.get(f"/containers/{number}/timeline").json()
    return code(body["came_from"]), code(body["expected_next"])


def on_board(client, department, number) -> tuple[str | None, str | None]:
    rows = client.get(f"/departments/{department}/containers").json()["containers"]
    (row,) = [r for r in rows if r["container_number"] == number]
    return code(row["came_from"]), code(row["expected_next"])


def test_red_lane_container_follows_damiettas_order(client):
    number = new_container(client, "red")
    visit(client, number, "classification_and_lane", 0, 1)
    assert on_timeline(client, number) == ("classification_and_lane", "physical_inspection")

    visit(client, number, "physical_inspection", 2)
    expected = ("classification_and_lane", "xray_queue")
    assert on_timeline(client, number) == expected
    assert on_board(client, "customs_inspection", number) == expected

    ok(record(client, number, "physical_inspection", "exit", at(3)))
    visit(client, number, "xray_queue", 4)
    assert on_board(client, "customs_xray", number) == ("physical_inspection", "xray_scan")
    # Starting the scan ends the queue at the same moment.
    ok(record(client, number, "xray_scan", "enter", at(5)))
    assert on_board(client, "customs_xray", number) == ("xray_queue", "agency_review")
    ok(record(client, number, "xray_scan", "exit", at(5.1)))
    assert on_timeline(client, number) == ("xray_scan", "agency_review")


@pytest.mark.parametrize("endorsement", ["densities", "suspicion"])
def test_after_densities_or_suspicion_it_goes_back_to_inspection(client, endorsement):
    number = new_container(client, "red")
    visit(client, number, "physical_inspection", 0, 1)
    ok(start_scan(client, number, at(2)))
    papers = {"report_number": "TEST-RPT-1", "memo_number": "TEST-MEMO-1"}
    ok(
        record(
            client,
            number,
            "xray_scan",
            "exit",
            at(3),
            outcome=endorsement,
            **(papers if endorsement == "suspicion" else {}),
        )
    )
    assert on_timeline(client, number) == ("xray_scan", "physical_inspection")

    visit(client, number, "physical_inspection", 4)
    # The return came from X-ray and does not go there again.
    assert on_board(client, "customs_inspection", number) == ("xray_scan", "agency_review")


def test_leaving_the_queue_without_a_scan_means_queueing_again(client):
    number = new_container(client, "red")
    visit(client, number, "physical_inspection", 0, 1)
    visit(client, number, "xray_queue", 2, 3)
    assert on_timeline(client, number) == ("xray_queue", "xray_queue")


def test_queueing_for_a_repeat_scan_leads_to_the_scan(client):
    number = new_container(client, "red")
    visit(client, number, "physical_inspection", 0, 1)
    ok(start_scan(client, number, at(2)))
    ok(record(client, number, "xray_scan", "exit", at(3)))
    visit(client, number, "xray_queue", 4)
    assert on_board(client, "customs_xray", number) == ("xray_scan", "xray_scan")


@pytest.mark.parametrize("lane", ["green", "blue", "yellow"])
def test_other_lanes_skip_inspection_xray_and_agencies(client, lane):
    number = new_container(client, lane)
    visit(client, number, "classification_and_lane", 0)
    assert on_timeline(client, number) == (None, "valuation")


def test_next_is_unknown_while_it_depends_on_the_lane(client):
    number = new_container(client, None)
    visit(client, number, "discharge_and_yard", 0, 1)
    assert on_timeline(client, number) == ("discharge_and_yard", "classification_and_lane")
    visit(client, number, "classification_and_lane", 2)
    assert on_board(client, "customs_risk", number) == ("discharge_and_yard", None)


def test_a_stage_already_done_in_parallel_is_not_next(client):
    number = new_container(client, "red")
    visit(client, number, "agency_review", 0)
    visit(client, number, "valuation", 1, 2)
    assert on_board(client, "regulatory_agencies", number) == (None, "duty_payment")


def test_nothing_before_the_first_stage_or_after_the_gate(client):
    number = new_container(client, "green")
    assert on_timeline(client, number) == (None, None)
    visit(client, number, "gate_out", 0)
    assert on_board(client, "customs_gate", number) == (None, None)
    ok(record(client, number, "gate_out", "exit", at(1)))
    assert on_timeline(client, number) == (None, None)


def test_route_names_the_stage_and_its_department(client):
    number = new_container(client, "red")
    visit(client, number, "physical_inspection", 0)
    next_stage = client.get(f"/containers/{number}/timeline").json()["expected_next"]
    assert next_stage["name_ar"] == "انتظار الفحص بالأشعة"
    assert next_stage["department"]["code"] == "customs_xray"
