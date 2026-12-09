from datetime import UTC, datetime, timedelta

import pytest

from app.models import EventType, Lane
from app.transitions import LoggedEvent, TransitionError, open_stages, validate_event

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
NOW = T0 + timedelta(days=10)
ENTER, EXIT = EventType.ENTER, EventType.EXIT


def ev(stage: str, kind: EventType, hours: float) -> LoggedEvent:
    return LoggedEvent(stage, kind, T0 + timedelta(hours=hours))


def check(history, new, *, red_lane_only=False, lane=None):
    validate_event(history, new, red_lane_only=red_lane_only, lane=lane, now=NOW)


def test_open_stages_tracks_enters_and_exits():
    history = [ev("a", ENTER, 0), ev("a", EXIT, 1), ev("b", ENTER, 1), ev("c", ENTER, 2)]
    assert open_stages(history) == {"b": T0 + timedelta(hours=1), "c": T0 + timedelta(hours=2)}


def test_enter_then_exit_is_valid():
    check([], ev("valuation", ENTER, 0))
    check([ev("valuation", ENTER, 0)], ev("valuation", EXIT, 2))


def test_cannot_enter_a_stage_twice_without_leaving():
    with pytest.raises(TransitionError, match="already in this stage"):
        check([ev("valuation", ENTER, 0)], ev("valuation", ENTER, 1))


def test_can_reenter_a_stage_after_leaving_it():
    check([ev("xray_scan", ENTER, 0), ev("xray_scan", EXIT, 1)], ev("xray_scan", ENTER, 3))


def test_cannot_exit_a_stage_never_entered():
    with pytest.raises(TransitionError, match="not in this stage"):
        check([], ev("valuation", EXIT, 0))


def test_exit_cannot_precede_entry():
    with pytest.raises(TransitionError, match="earlier than the last event"):
        check([ev("valuation", ENTER, 5)], ev("valuation", EXIT, 4))


def test_parallel_stages_are_allowed():
    # Agency review and valuation can run at the same time.
    check([ev("agency_review", ENTER, 0)], ev("valuation", ENTER, 1))


def test_red_only_stage_rejected_for_green_lane():
    with pytest.raises(TransitionError, match="red lane only"):
        check([], ev("xray_scan", ENTER, 0), red_lane_only=True, lane=Lane.GREEN)


@pytest.mark.parametrize("lane", [Lane.RED, None])
def test_red_only_stage_allowed_for_red_or_unknown_lane(lane):
    check([], ev("xray_scan", ENTER, 0), red_lane_only=True, lane=lane)


def test_nothing_after_gate_out():
    history = [ev("gate_out", ENTER, 0), ev("gate_out", EXIT, 1)]
    with pytest.raises(TransitionError, match="left the port"):
        check(history, ev("valuation", ENTER, 2))


def test_future_events_are_rejected():
    future = LoggedEvent("valuation", ENTER, NOW + timedelta(hours=1))
    with pytest.raises(TransitionError, match="future"):
        check([], future)


def test_small_clock_skew_is_tolerated():
    check([], LoggedEvent("valuation", ENTER, NOW + timedelta(minutes=2)))
