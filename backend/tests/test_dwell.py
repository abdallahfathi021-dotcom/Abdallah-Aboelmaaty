from datetime import UTC, datetime, timedelta

from app.dwell import build_timeline, build_visits
from app.models import EventType
from app.transitions import LoggedEvent

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
ENTER, EXIT = EventType.ENTER, EventType.EXIT
H = timedelta(hours=1)


def ev(stage: str, kind: EventType, hours: float) -> LoggedEvent:
    return LoggedEvent(stage, kind, T0 + timedelta(hours=hours))


def test_no_events_gives_an_empty_timeline():
    timeline = build_timeline([], now=T0)
    assert timeline.visits == []
    assert timeline.elapsed == timedelta()
    assert timeline.started_at is None


def test_closed_visit_dwell_is_exit_minus_enter():
    (visit,) = build_visits([ev("valuation", ENTER, 1), ev("valuation", EXIT, 4)])
    assert visit.dwell(now=T0 + 100 * H) == 3 * H
    assert not visit.is_open


def test_open_visit_is_measured_up_to_now():
    timeline = build_timeline([ev("xray_scan", ENTER, 2)], now=T0 + 5 * H)
    (current,) = timeline.current
    assert current.stage_code == "xray_scan"
    assert current.dwell(timeline.now) == 3 * H
    assert timeline.elapsed == 3 * H


def test_waiting_time_is_the_gap_between_stages():
    events = [
        ev("discharge_and_yard", ENTER, 0),
        ev("discharge_and_yard", EXIT, 10),
        # 6 hours with nobody working on the container
        ev("physical_inspection", ENTER, 16),
        ev("physical_inspection", EXIT, 18),
    ]
    timeline = build_timeline(events, now=T0 + 18 * H)
    assert timeline.elapsed == 18 * H
    assert timeline.waiting == 6 * H
    assert timeline.stage_totals == {"discharge_and_yard": 10 * H, "physical_inspection": 2 * H}


def test_parallel_stages_are_not_counted_as_waiting():
    events = [
        ev("agency_review", ENTER, 0),
        ev("valuation", ENTER, 1),
        ev("valuation", EXIT, 3),
        ev("agency_review", EXIT, 5),
    ]
    timeline = build_timeline(events, now=T0 + 5 * H)
    assert timeline.waiting == timedelta()
    assert timeline.stage_totals == {"agency_review": 5 * H, "valuation": 2 * H}


def test_repeat_visits_add_up():
    events = [
        ev("xray_scan", ENTER, 0),
        ev("xray_scan", EXIT, 1),
        ev("xray_scan", ENTER, 3),
        ev("xray_scan", EXIT, 5),
    ]
    timeline = build_timeline(events, now=T0 + 5 * H)
    assert len(timeline.visits) == 2
    assert timeline.stage_totals["xray_scan"] == 3 * H
    assert timeline.waiting == 2 * H


def test_gate_out_stops_the_clock():
    events = [
        ev("customs_release", ENTER, 0),
        ev("customs_release", EXIT, 2),
        ev("gate_out", ENTER, 4),
        ev("gate_out", EXIT, 5),
    ]
    timeline = build_timeline(events, now=T0 + 100 * H)
    assert timeline.completed_at == T0 + 5 * H
    assert timeline.elapsed == 5 * H
    assert timeline.waiting == 2 * H
    assert timeline.current == []


def test_unmatched_exit_is_ignored():
    timeline = build_timeline([ev("valuation", EXIT, 1)], now=T0 + 2 * H)
    assert timeline.visits == []
