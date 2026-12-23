from datetime import UTC, datetime, timedelta

import pytest

from app.alerts import (
    AlertKey,
    CloseReason,
    OpenAlert,
    RecentExit,
    StoragePolicy,
    due_alerts,
    missed_alerts,
    reconcile,
)
from app.models import AlertKind, EventType
from app.transitions import LoggedEvent

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
H = timedelta(hours=1)
D = timedelta(days=1)
ENTER, EXIT = EventType.ENTER, EventType.EXIT
OVER, STORAGE = AlertKind.STAGE_OVER_TARGET, AlertKind.FREE_STORAGE_ENDING


def ev(stage: str, kind: EventType, hours: float) -> LoggedEvent:
    return LoggedEvent(stage, kind, T0 + timedelta(hours=hours))


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


# --- over target -----------------------------------------------------------


def test_open_visit_past_its_target_is_due_from_the_deadline():
    events = {1: [ev("physical_inspection", ENTER, 0)]}
    due = due_alerts(events, {"physical_inspection": 240}, None, now=at(5))
    (alert,) = due.values()
    assert alert.key == AlertKey(OVER, 1, "physical_inspection")
    assert alert.opened_at == alert.due_at == at(4)
    assert alert.visit_entered_at == T0
    assert alert.target_minutes == 240


def test_nothing_is_due_before_or_exactly_at_the_target():
    events = {1: [ev("physical_inspection", ENTER, 0)]}
    assert due_alerts(events, {"physical_inspection": 240}, None, now=at(3)) == {}
    assert due_alerts(events, {"physical_inspection": 240}, None, now=at(4)) == {}


def test_stage_without_a_target_never_raises_an_alert():
    events = {1: [ev("xray_scan", ENTER, 0)]}
    assert due_alerts(events, {}, None, now=at(1000)) == {}


def test_closed_visit_is_not_due_even_if_it_was_slow():
    events = {1: [ev("xray_scan", ENTER, 0), ev("xray_scan", EXIT, 10)]}
    assert due_alerts(events, {"xray_scan": 120}, None, now=at(11)) == {}


def test_inspection_and_xray_are_measured_separately_in_damietta_order():
    # Inspection first, then X-ray: a slow inspection must not count
    # against the X-ray target.
    events = {
        1: [
            ev("physical_inspection", ENTER, 0),
            ev("physical_inspection", EXIT, 20),
            ev("xray_scan", ENTER, 21),
        ]
    }
    targets = {"physical_inspection": 480, "xray_scan": 240}
    assert due_alerts(events, targets, None, now=at(24)) == {}
    (alert,) = due_alerts(events, targets, None, now=at(26)).values()
    assert alert.key.stage_code == "xray_scan"
    assert alert.due_at == at(25)


def test_gated_out_container_raises_nothing():
    events = {
        1: [
            ev("agency_review", ENTER, 0),
            ev("gate_out", ENTER, 5),
            ev("gate_out", EXIT, 6),
        ]
    }
    assert due_alerts(events, {"agency_review": 60}, StoragePolicy(1, 1), now=at(500)) == {}


# --- free storage ----------------------------------------------------------


def test_storage_alert_opens_warning_days_before_the_free_period_ends():
    events = {7: [ev("discharge_and_yard", ENTER, 0), ev("discharge_and_yard", EXIT, 10)]}
    policy = StoragePolicy(free_days=3, warning_days=1)
    assert due_alerts(events, {}, policy, now=T0 + 2 * D - H) == {}
    (alert,) = due_alerts(events, {}, policy, now=T0 + 2 * D).values()
    assert alert.key == AlertKey(STORAGE, 7, "discharge_and_yard")
    assert alert.opened_at == T0 + 2 * D
    assert alert.due_at == T0 + 3 * D
    assert alert.target_minutes is None


def test_storage_alert_stays_due_after_the_free_period_until_gate_out():
    events = {7: [ev("discharge_and_yard", ENTER, 0)]}
    policy = StoragePolicy(free_days=3, warning_days=1)
    assert due_alerts(events, {}, policy, now=T0 + 10 * D)
    events[7] += [ev("gate_out", ENTER, 240), ev("gate_out", EXIT, 241)]
    assert due_alerts(events, {}, policy, now=T0 + 11 * D) == {}


def test_storage_period_counts_from_the_first_discharge():
    events = {
        7: [
            ev("discharge_and_yard", ENTER, 0),
            ev("discharge_and_yard", EXIT, 5),
            ev("discharge_and_yard", ENTER, 30),
        ]
    }
    (alert,) = due_alerts(events, {}, StoragePolicy(2, 0), now=T0 + 2 * D).values()
    assert alert.visit_entered_at == T0


def test_no_storage_alert_without_discharge_or_policy():
    events = {7: [ev("pre_registration", ENTER, 0)]}
    assert due_alerts(events, {}, StoragePolicy(1, 1), now=T0 + 30 * D) == {}
    events = {7: [ev("discharge_and_yard", ENTER, 0)]}
    assert due_alerts(events, {}, None, now=T0 + 30 * D) == {}


@pytest.mark.parametrize(("free", "warn"), [(0, 0), (3, 4), (3, -1)])
def test_storage_policy_rejects_nonsense(free, warn):
    with pytest.raises(ValueError):
        StoragePolicy(free, warn)


# --- reconcile -------------------------------------------------------------


def test_reconcile_opens_new_and_keeps_existing():
    events = {
        1: [ev("xray_scan", ENTER, 0)],
        2: [ev("xray_scan", ENTER, 1)],
    }
    due = due_alerts(events, {"xray_scan": 120}, None, now=at(10))
    existing = [OpenAlert(50, AlertKey(OVER, 1, "xray_scan"), T0)]
    to_open, to_close = reconcile(existing, due, events, now=at(10))
    assert [a.key.container_id for a in to_open] == [2]
    assert to_close == []


def test_reconcile_closes_when_the_container_left_the_stage():
    events = {1: [ev("xray_scan", ENTER, 0), ev("xray_scan", EXIT, 7)]}
    existing = [OpenAlert(50, AlertKey(OVER, 1, "xray_scan"), T0)]
    due = due_alerts(events, {"xray_scan": 120}, None, now=at(10))
    to_open, (closing,) = reconcile(existing, due, events, now=at(10))
    assert to_open == []
    assert closing.alert_id == 50
    assert closing.closed_at == at(7)
    assert closing.reason == CloseReason.LEFT_STAGE


def test_reconcile_replaces_the_alert_of_an_earlier_visit():
    events = {
        1: [
            ev("agency_review", ENTER, 0),
            ev("agency_review", EXIT, 5),
            ev("agency_review", ENTER, 6),
        ]
    }
    existing = [OpenAlert(50, AlertKey(OVER, 1, "agency_review"), T0)]
    due = due_alerts(events, {"agency_review": 120}, None, now=at(9))
    (opened,), (closing,) = reconcile(existing, due, events, now=at(9))
    assert opened.visit_entered_at == at(6)
    assert (closing.closed_at, closing.reason) == (at(5), CloseReason.LEFT_STAGE)


def test_reconcile_closes_storage_alert_at_gate_out():
    events = {
        7: [
            ev("discharge_and_yard", ENTER, 0),
            ev("gate_out", ENTER, 70),
            ev("gate_out", EXIT, 71),
        ]
    }
    existing = [OpenAlert(9, AlertKey(STORAGE, 7, "discharge_and_yard"), T0)]
    due = due_alerts(events, {}, StoragePolicy(3, 1), now=at(80))
    _, (closing,) = reconcile(existing, due, events, now=at(80))
    assert (closing.closed_at, closing.reason) == (at(71), CloseReason.GATED_OUT)


def test_reconcile_closes_now_when_the_target_was_removed():
    events = {1: [ev("valuation", ENTER, 0)]}
    existing = [OpenAlert(50, AlertKey(OVER, 1, "valuation"), T0)]
    _, (closing,) = reconcile(existing, {}, events, now=at(10))
    assert (closing.closed_at, closing.reason) == (at(10), CloseReason.NO_LONGER_DUE)


# --- delays that started and ended between two checks ----------------------


def test_visit_that_crossed_its_target_between_checks_is_missed():
    events = {
        1: [ev("physical_inspection", ENTER, 0), ev("physical_inspection", EXIT, 6)],
    }
    exits = [RecentExit(1, "physical_inspection", at(6))]
    (missed,) = missed_alerts(events, exits, {"physical_inspection": 240}, None, known=[])
    assert missed.due.key == AlertKey(OVER, 1, "physical_inspection")
    assert missed.due.visit_entered_at == T0
    assert missed.due.opened_at == missed.due.due_at == at(4)
    assert missed.due.target_minutes == 240
    assert (missed.closed_at, missed.reason) == (at(6), CloseReason.LEFT_STAGE)


def test_visit_within_its_target_or_without_one_is_not_missed():
    events = {
        1: [
            ev("physical_inspection", ENTER, 0),
            ev("physical_inspection", EXIT, 4),
            ev("valuation", ENTER, 5),
            ev("valuation", EXIT, 50),
        ]
    }
    exits = [RecentExit(1, "physical_inspection", at(4)), RecentExit(1, "valuation", at(50))]
    assert missed_alerts(events, exits, {"physical_inspection": 240}, None, known=[]) == []


def test_only_visits_ending_with_a_recent_exit_are_looked_at():
    # The first X-ray visit was long ago, before the check could have seen
    # it: setting a target now must not rewrite that history.
    events = {
        1: [
            ev("xray_scan", ENTER, 0),
            ev("xray_scan", EXIT, 10),
            ev("xray_scan", ENTER, 20),
            ev("xray_scan", EXIT, 25),
        ]
    }
    exits = [RecentExit(1, "xray_scan", at(25))]
    (missed,) = missed_alerts(events, exits, {"xray_scan": 120}, None, known=[])
    assert missed.due.visit_entered_at == at(20)


def test_alert_a_check_already_stored_is_not_missed_again():
    events = {1: [ev("agency_review", ENTER, 0), ev("agency_review", EXIT, 9)]}
    exits = [RecentExit(1, "agency_review", at(9))] * 2
    known = [(OVER, 1, "agency_review", T0)]
    assert missed_alerts(events, exits, {"agency_review": 120}, None, known=known) == []
    # The same exit listed twice is still stored once.
    assert len(missed_alerts(events, exits, {"agency_review": 120}, None, known=[])) == 1


def test_inspection_and_xray_are_missed_separately():
    events = {
        1: [
            ev("physical_inspection", ENTER, 0),
            ev("physical_inspection", EXIT, 6),
            ev("xray_scan", ENTER, 7),
            ev("xray_scan", EXIT, 10),
        ]
    }
    exits = [RecentExit(1, "physical_inspection", at(6)), RecentExit(1, "xray_scan", at(10))]
    targets = {"physical_inspection": 240, "xray_scan": 120}
    missed = missed_alerts(events, exits, targets, None, known=[])
    assert [m.due.key.stage_code for m in missed] == ["physical_inspection", "xray_scan"]
    assert [m.due.opened_at for m in missed] == [at(4), at(9)]


def test_gate_out_after_the_storage_warning_is_missed():
    events = {
        7: [
            ev("discharge_and_yard", ENTER, 0),
            ev("gate_out", ENTER, 60),
            ev("gate_out", EXIT, 61),
        ]
    }
    exits = [RecentExit(7, "gate_out", at(61))]
    (missed,) = missed_alerts(events, exits, {}, StoragePolicy(3, 1), known=[])
    assert missed.due.key == AlertKey(STORAGE, 7, "discharge_and_yard")
    assert (missed.due.opened_at, missed.due.due_at) == (at(48), at(72))
    assert (missed.closed_at, missed.reason) == (at(61), CloseReason.GATED_OUT)


def test_slow_gate_out_after_the_storage_warning_misses_both_alerts():
    events = {
        7: [
            ev("discharge_and_yard", ENTER, 0),
            ev("gate_out", ENTER, 60),
            ev("gate_out", EXIT, 64),
        ]
    }
    exits = [RecentExit(7, "gate_out", at(64))]
    missed = missed_alerts(events, exits, {"gate_out": 2}, StoragePolicy(3, 1), known=[])
    assert [m.due.key.kind for m in missed] == [OVER, STORAGE]


def test_gate_out_before_the_storage_warning_or_without_a_policy_is_not_missed():
    events = {
        7: [
            ev("discharge_and_yard", ENTER, 0),
            ev("gate_out", ENTER, 40),
            ev("gate_out", EXIT, 41),
        ]
    }
    exits = [RecentExit(7, "gate_out", at(41))]
    assert missed_alerts(events, exits, {}, StoragePolicy(3, 1), known=[]) == []
    assert missed_alerts(events, exits, {}, None, known=[]) == []
