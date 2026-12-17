import random
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.boards import BoardFilter, day_bounds, department_board
from app.dwell import build_visits
from app.lanes import container_lane
from app.models import Container, Department, EventType, Lane, Shipment, Stage
from app.seed_demo import seed
from app.transitions import LoggedEvent
from tests.helpers import create_container, create_shipment, record, set_lane

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
CAIRO = ZoneInfo("Africa/Cairo")


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def ok(response) -> None:
    assert response.status_code == 201, response.text


def board(client, department: str, **params) -> dict:
    response = client.get(
        f"/departments/{department}/containers", params={"day": "2026-03-01"} | params
    )
    assert response.status_code == 200, response.text
    return response.json()


def red_container(client) -> str:
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    return create_container(client, shipment_id=shipment["id"])["number"]


def test_day_bounds_follow_the_port_time_zone():
    start, end = day_bounds(date(2026, 3, 1), CAIRO)
    # Cairo is UTC+2 in March 2026.
    assert start == datetime(2026, 2, 28, 22, 0, tzinfo=UTC)
    assert end - start == timedelta(days=1)


def test_a_return_to_inspection_is_open_from_its_own_entry(client):
    # Damietta order: inspection, then X-ray. An X-ray image with densities or
    # a suspicion sends the container back to inspection for a second visit.
    number = red_container(client)
    ok(record(client, number, "physical_inspection", "enter", at(0)))
    ok(record(client, number, "physical_inspection", "exit", at(2)))
    ok(record(client, number, "xray_scan", "enter", at(3)))
    ok(record(client, number, "xray_scan", "exit", at(4), outcome="densities"))
    ok(record(client, number, "physical_inspection", "enter", at(6)))

    result = board(client, "customs_inspection")
    (row,) = result["containers"]
    assert row["container_number"] == number
    assert datetime.fromisoformat(row["entered_at"]) == at(6)
    assert row["after_xray"] == "densities"
    assert row["open_hold"] is False
    assert result["stages"][0]["entered_on_day"] == 2
    assert result["stages"][0]["left_on_day"] == 1
    assert board(client, "customs_xray")["containers"] == []


def test_an_exit_at_the_same_instant_as_the_entry_closes_the_visit(client):
    number = create_container(client)["number"]
    ok(record(client, number, "valuation", "enter", at(1)))
    ok(record(client, number, "valuation", "exit", at(1)))

    result = board(client, "customs_valuation")
    assert result["containers"] == []
    assert result["stages"][0]["in_stage_now"] == 0


def test_lane_filter_uses_the_strictest_declaration_and_skips_unassigned(client):
    mixed = create_shipment(client)
    set_lane(client, mixed["id"], "green")
    set_lane(client, mixed["id"], "red")
    red = create_container(client, shipment_id=mixed["id"])["number"]
    no_lane = create_container(client)["number"]
    for number in (red, no_lane):
        ok(record(client, number, "valuation", "enter", at(0)))

    assert [
        c["container_number"] for c in board(client, "customs_valuation", lane="red")["containers"]
    ] == [red]
    assert board(client, "customs_valuation", lane="green")["containers"] == []
    assert board(client, "customs_valuation")["total_containers"] == 2


def _reference(session, stage_ids, lane, day_start, day_end):
    """The board computed the slow way: every event, paired in Python."""
    stages = {s.id: s.code for s in session.scalars(select(Stage))}
    ids = {code: stage_id for stage_id, code in stages.items()}
    codes = {stages[i] for i in stage_ids}
    containers = session.scalars(
        select(Container).options(
            selectinload(Container.events),
            selectinload(Container.shipment).selectinload(Shipment.declarations),
        )
    )
    visits, entered, left = [], defaultdict(int), defaultdict(int)
    for container in containers:
        if lane is not None and container_lane(container) is not lane:
            continue
        events = [
            LoggedEvent(stages[e.stage_id], e.event_type, e.occurred_at)
            for e in sorted(container.events, key=lambda e: (e.occurred_at, e.id))
        ]
        for visit in build_visits(events):
            if visit.is_open and visit.stage_code in codes:
                visits.append((visit.entered_at, container.id, ids[visit.stage_code]))
        for event in events:
            if event.stage_code in codes and day_start <= event.occurred_at < day_end:
                counter = entered if event.event_type is EventType.ENTER else left
                counter[event.stage_code] += 1
    return sorted(visits), dict(entered), dict(left)


def test_board_matches_pairing_the_full_history_in_python(session):
    now = datetime.now(UTC)
    seed(session, 150, random.Random(11), now, history_days=30)
    day_start, day_end = day_bounds(now.astimezone(CAIRO).date(), CAIRO)
    stage_codes = {s.id: s.code for s in session.scalars(select(Stage))}

    departments = session.scalars(select(Department).options(selectinload(Department.stages)))
    checked = 0
    for department in departments:
        stage_ids = [s.id for s in sorted(department.stages, key=lambda s: s.sequence)]
        for lane in (None, Lane.RED, Lane.GREEN):
            result = department_board(
                session, BoardFilter(stage_ids, lane=lane), day_start, day_end, limit=10_000
            )
            visits, entered, left = _reference(session, stage_ids, lane, day_start, day_end)
            got = [(v.entered_at, v.container_id, v.stage_id) for v in result.visits]
            assert got == visits, (department.code, lane)
            assert result.total == len(visits)
            for counts in result.counts:
                code = stage_codes[counts.stage_id]
                assert counts.entered_on_day == entered.get(code, 0)
                assert counts.left_on_day == left.get(code, 0)
                assert counts.in_stage_now == sum(1 for v in visits if v[2] == counts.stage_id)
            checked += len(visits)
    assert checked > 0  # the seed left some containers part-way along their path


def test_first_inspection_and_suspicion_returns_are_told_apart(client):
    first = red_container(client)
    ok(record(client, first, "physical_inspection", "enter", at(0)))

    returned = red_container(client)
    ok(record(client, returned, "physical_inspection", "enter", at(0)))
    ok(record(client, returned, "physical_inspection", "exit", at(1)))
    ok(record(client, returned, "xray_scan", "enter", at(2)))
    papers = {"report_number": "TEST-RPT-0002", "memo_number": "TEST-MEMO-0002"}
    ok(record(client, returned, "xray_scan", "exit", at(3), outcome="suspicion", **papers))
    ok(record(client, returned, "physical_inspection", "enter", at(4)))

    rows = {r["container_number"]: r for r in board(client, "customs_inspection")["containers"]}
    assert rows[first]["after_xray"] is None
    assert rows[first]["open_hold"] is False
    assert rows[returned]["after_xray"] == "suspicion"
    assert rows[returned]["open_hold"] is True
