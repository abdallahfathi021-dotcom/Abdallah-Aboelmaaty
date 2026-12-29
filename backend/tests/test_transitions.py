from datetime import UTC, datetime, timedelta

import pytest

from app.models import EventType, Lane
from app.transitions import (
    LoggedEvent,
    TransitionError,
    ends_xray_queue,
    finished_returns,
    open_stages,
    pending_return_inspection,
    return_after_xray,
    validate_event,
)

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
NOW = T0 + timedelta(days=10)
ENTER, EXIT = EventType.ENTER, EventType.EXIT


def ev(stage: str, kind: EventType, hours: float, outcome: str | None = None) -> LoggedEvent:
    return LoggedEvent(stage, kind, T0 + timedelta(hours=hours), outcome)


def check(history, new, *, red_lane_only=False, lane=None, has_open_hold=False):
    validate_event(
        history,
        new,
        red_lane_only=red_lane_only,
        lane=lane,
        now=NOW,
        has_open_hold=has_open_hold,
    )


INSPECTED = [ev("physical_inspection", ENTER, 0), ev("physical_inspection", EXIT, 2)]
QUEUED = [*INSPECTED, ev("xray_queue", ENTER, 2.5)]


def scanned(endorsement: str, at: float = 4) -> list[LoggedEvent]:
    """Inspection, the X-ray queue, then a scan ending with ``endorsement``."""
    return [
        *QUEUED,
        ev("xray_queue", EXIT, at - 1),
        ev("xray_scan", ENTER, at - 1),
        ev("xray_scan", EXIT, at, endorsement),
    ]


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
    check([*scanned("no_notes"), ev("xray_queue", ENTER, 5)], ev("xray_scan", ENTER, 6))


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
    check(INSPECTED, ev("xray_queue", ENTER, 3), red_lane_only=True, lane=lane)
    check(QUEUED, ev("xray_scan", ENTER, 3), red_lane_only=True, lane=lane)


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


@pytest.mark.parametrize("stage", ["xray_queue", "xray_scan"])
def test_xray_needs_a_finished_inspection(stage):
    with pytest.raises(TransitionError, match="finished physical inspection"):
        check([], ev(stage, ENTER, 0))
    # Still inside inspection: the sample is not taken yet.
    with pytest.raises(TransitionError, match="finished physical inspection"):
        check([ev("physical_inspection", ENTER, 0)], ev(stage, ENTER, 1))


def test_xray_scan_needs_a_queue_entry():
    with pytest.raises(TransitionError, match="queue entry first"):
        check(INSPECTED, ev("xray_scan", ENTER, 3))
    check(INSPECTED, ev("xray_queue", ENTER, 3))
    # Still in the queue, or already called out of it.
    check(QUEUED, ev("xray_scan", ENTER, 3))
    check([*QUEUED, ev("xray_queue", EXIT, 3)], ev("xray_scan", ENTER, 3.1))
    # No wait at all is a queue of zero length.
    check(QUEUED, ev("xray_scan", ENTER, 2.5))


def test_each_scan_needs_its_own_queue_entry():
    with pytest.raises(TransitionError, match="queue entry first"):
        check(scanned("no_notes"), ev("xray_scan", ENTER, 6))


def test_scan_cannot_start_before_the_queue():
    with pytest.raises(TransitionError, match="earlier than the last X-ray queue event"):
        check(QUEUED, ev("xray_scan", ENTER, 2.2))
    with pytest.raises(TransitionError, match="earlier than the last X-ray queue event"):
        check([*QUEUED, ev("xray_queue", EXIT, 4)], ev("xray_scan", ENTER, 3))


def test_cannot_queue_during_or_before_an_earlier_scan():
    scanning = [*QUEUED, ev("xray_queue", EXIT, 3), ev("xray_scan", ENTER, 3)]
    with pytest.raises(TransitionError, match="being scanned"):
        check(scanning, ev("xray_queue", ENTER, 3.5))
    with pytest.raises(TransitionError, match="earlier than the last X-ray scan"):
        check(scanned("no_notes", at=4), ev("xray_queue", ENTER, 3.5))
    check(scanned("no_notes", at=4), ev("xray_queue", ENTER, 4))


def test_a_scan_from_before_the_queue_was_recorded_can_be_followed_by_another():
    old = [*INSPECTED, ev("xray_scan", ENTER, 3), ev("xray_scan", EXIT, 5, "densities")]
    with pytest.raises(TransitionError, match="queue entry first"):
        check(old, ev("xray_scan", ENTER, 6))
    check([*old, ev("xray_queue", ENTER, 6)], ev("xray_scan", ENTER, 7))


def test_starting_the_scan_ends_an_open_queue():
    start = ev("xray_scan", ENTER, 3)
    assert ends_xray_queue(QUEUED, start)
    assert not ends_xray_queue([*QUEUED, ev("xray_queue", EXIT, 3)], start)
    assert not ends_xray_queue(QUEUED, ev("valuation", ENTER, 3))


def test_inspection_finished_after_the_scan_time_does_not_count():
    with pytest.raises(TransitionError, match="finished physical inspection"):
        check(INSPECTED, ev("xray_scan", ENTER, 1))


@pytest.mark.parametrize("outcome", [None, "", "clean", "NO_NOTES"])
def test_xray_exit_needs_an_endorsement(outcome):
    history = [*INSPECTED, ev("xray_scan", ENTER, 3)]
    with pytest.raises(TransitionError, match="endorsement"):
        check(history, ev("xray_scan", EXIT, 4, outcome))


@pytest.mark.parametrize("endorsement", ["no_notes", "densities", "suspicion"])
def test_xray_exit_accepts_each_endorsement(endorsement):
    check([*INSPECTED, ev("xray_scan", ENTER, 3)], ev("xray_scan", EXIT, 4, endorsement))


def test_other_stages_keep_free_text_outcomes():
    check([ev("valuation", ENTER, 0)], ev("valuation", EXIT, 1, "anything"))


def test_release_after_a_clean_image():
    assert pending_return_inspection(scanned("no_notes")) is None
    check(scanned("no_notes"), ev("customs_release", ENTER, 5))


@pytest.mark.parametrize("endorsement", ["densities", "suspicion"])
def test_release_waits_for_the_return_to_inspection(endorsement):
    history = scanned(endorsement)
    assert pending_return_inspection(history) == endorsement
    with pytest.raises(TransitionError, match="back to physical inspection"):
        check(history, ev("customs_release", ENTER, 5))

    # Back in inspection, but not finished yet.
    history.append(ev("physical_inspection", ENTER, 5))
    with pytest.raises(TransitionError, match="back to physical inspection"):
        check(history, ev("customs_release", ENTER, 6))

    with pytest.raises(TransitionError, match="needs a result"):
        check(history, ev("physical_inspection", EXIT, 7))
    with pytest.raises(TransitionError, match="needs a result"):
        check(history, ev("physical_inspection", EXIT, 7, "opened"))
    left = ev("physical_inspection", EXIT, 7, "no_violation_found")
    check(history, left)
    history.append(left)
    assert pending_return_inspection(history) is None
    check(history, ev("customs_release", ENTER, 8))


def test_return_inspection_can_be_scanned_again():
    history = [*scanned("densities"), ev("physical_inspection", ENTER, 5)]
    history.append(ev("physical_inspection", EXIT, 6))
    history.append(ev("xray_queue", ENTER, 6.5))
    check(history, ev("xray_scan", ENTER, 7))
    history += [
        ev("xray_queue", EXIT, 7),
        ev("xray_scan", ENTER, 7),
        ev("xray_scan", EXIT, 8, "densities"),
    ]
    # The latest scan asks for another return to inspection.
    with pytest.raises(TransitionError, match="back to physical inspection"):
        check(history, ev("customs_release", ENTER, 9))


def test_free_text_outcomes_from_before_endorsements_do_not_block_release():
    history = [*INSPECTED, ev("xray_scan", ENTER, 3), ev("xray_scan", EXIT, 4, "suspect")]
    check(history, ev("customs_release", ENTER, 5))


def test_open_hold_blocks_release():
    with pytest.raises(TransitionError, match="open hold"):
        check([], ev("customs_release", ENTER, 0), has_open_hold=True)
    # Other stages are not blocked by a hold.
    check([], ev("valuation", ENTER, 0), has_open_hold=True)


def test_return_after_xray_names_the_endorsement():
    history = scanned("suspicion")
    assert return_after_xray(history, INSPECTED[0].occurred_at) is None
    assert return_after_xray(history, T0 + timedelta(hours=5)) == "suspicion"
    clean = scanned("no_notes")
    assert return_after_xray(clean, T0 + timedelta(hours=5)) is None


def test_first_inspection_needs_no_result():
    check(INSPECTED[:1], INSPECTED[1])


def test_inspection_after_a_clean_image_needs_no_result():
    history = [*scanned("no_notes"), ev("physical_inspection", ENTER, 5)]
    check(history, ev("physical_inspection", EXIT, 6))


def test_one_endorsement_gives_one_return():
    first = ev("physical_inspection", EXIT, 6, "violation_found")
    history = [
        *scanned("suspicion"),
        ev("physical_inspection", ENTER, 5),
        first,
        ev("physical_inspection", ENTER, 7),
    ]
    check(history, ev("physical_inspection", EXIT, 8))
    history.append(ev("physical_inspection", EXIT, 8))
    assert list(finished_returns(history)) == [("suspicion", first)]
