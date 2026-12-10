from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.boards import day_bounds, open_visits, stage_counts
from app.models import EventType
from app.transitions import LoggedEvent

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
ENTER, EXIT = EventType.ENTER, EventType.EXIT
INSPECTION = {"physical_inspection", "xray_scan"}


def ev(stage: str, kind: EventType, hours: float) -> LoggedEvent:
    return LoggedEvent(stage, kind, T0 + timedelta(hours=hours))


def test_only_open_visits_in_the_department_stages_are_listed():
    events = {
        1: [ev("physical_inspection", ENTER, 0), ev("physical_inspection", EXIT, 2)],
        2: [ev("physical_inspection", ENTER, 1)],
        3: [ev("valuation", ENTER, 0)],  # another department
    }
    (visit,) = open_visits(events, INSPECTION)
    assert visit.container_id == 2
    assert visit.visit.stage_code == "physical_inspection"
    assert visit.dwell(now=T0 + timedelta(hours=4)) == timedelta(hours=3)


def test_open_visits_are_sorted_oldest_first():
    events = {
        10: [ev("xray_scan", ENTER, 5)],
        11: [ev("physical_inspection", ENTER, 1)],
        12: [ev("physical_inspection", ENTER, 3)],
    }
    assert [v.container_id for v in open_visits(events, INSPECTION)] == [11, 12, 10]


def test_a_repeat_visit_is_open_from_its_own_entry():
    events = {
        1: [
            ev("physical_inspection", ENTER, 0),
            ev("physical_inspection", EXIT, 2),
            ev("physical_inspection", ENTER, 6),
        ]
    }
    (visit,) = open_visits(events, INSPECTION)
    assert visit.visit.entered_at == T0 + timedelta(hours=6)


def test_day_bounds_follow_the_port_time_zone():
    start, end = day_bounds(date(2026, 3, 1), ZoneInfo("Africa/Cairo"))
    # Cairo is UTC+2 in March 2026.
    assert start == datetime(2026, 2, 28, 22, 0, tzinfo=UTC)
    assert end - start == timedelta(days=1)


def test_stage_counts_for_now_and_for_the_day():
    events = {
        1: [ev("physical_inspection", ENTER, -10), ev("physical_inspection", EXIT, 1)],
        2: [ev("physical_inspection", ENTER, 2)],
        3: [ev("physical_inspection", ENTER, 3), ev("physical_inspection", EXIT, 4)],
        4: [ev("physical_inspection", ENTER, 30)],  # next day
    }
    flat = [e for es in events.values() for e in es]
    current = open_visits(events, INSPECTION)
    counts = stage_counts(
        ["physical_inspection", "xray_scan"],
        flat,
        current,
        day_start=T0 - timedelta(hours=8),
        day_end=T0 + timedelta(hours=16),
    )
    inspection, xray = counts
    assert inspection.stage_code == "physical_inspection"
    assert (inspection.in_stage_now, inspection.entered_on_day, inspection.left_on_day) == (
        2,
        2,
        2,
    )
    assert (xray.in_stage_now, xray.entered_on_day, xray.left_on_day) == (0, 0, 0)
