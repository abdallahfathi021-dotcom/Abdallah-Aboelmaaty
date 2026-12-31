from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app import alert_job
from app.alert_job import run_check, storage_policy
from app.alerts import StoragePolicy
from app.auth import KEEP_ENDED_TOKENS, issue_token
from app.config import Settings
from app.models import AccessToken, Alert, AlertCheck, AlertKind
from tests.helpers import create_container, create_shipment, record, set_lane, start_scan

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
H = timedelta(hours=1)
D = timedelta(days=1)


def red_container(client) -> str:
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    return create_container(client, shipment_id=shipment["id"])["number"]


def alerts(session) -> list[Alert]:
    session.expire_all()
    return list(session.scalars(select(Alert).order_by(Alert.id)))


def test_over_target_alert_opens_once_and_closes_when_the_stage_ends(client, session):
    number = red_container(client)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    assert record(client, number, "physical_inspection", "enter", T0).status_code == 201

    assert run_check(session, T0 + 3 * H, None).opened == 0
    result = run_check(session, T0 + 6 * H, None)
    assert (result.opened, result.closed) == (1, 0)
    # A second run changes nothing.
    assert run_check(session, T0 + 7 * H, None).opened == 0

    (alert,) = alerts(session)
    assert alert.kind is AlertKind.STAGE_OVER_TARGET
    assert alert.stage.code == "physical_inspection"
    assert alert.department.code == "customs_inspection"
    assert alert.opened_at == T0 + 4 * H
    assert alert.target_minutes == 240
    assert alert.closed_at is None

    record(client, number, "physical_inspection", "exit", T0 + 8 * H)
    assert run_check(session, T0 + 9 * H, None).closed == 1
    (alert,) = alerts(session)
    assert alert.closed_at == T0 + 8 * H
    assert alert.close_reason == "left_stage"


def test_xray_after_inspection_gets_its_own_alert(client, session):
    number = red_container(client)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    client.patch("/stages/xray_scan", json={"target_minutes": 120})
    record(client, number, "physical_inspection", "enter", T0)
    run_check(session, T0 + 5 * H, None)
    record(client, number, "physical_inspection", "exit", T0 + 6 * H)
    start_scan(client, number, T0 + 7 * H)
    run_check(session, T0 + 10 * H, None)

    inspection, xray = alerts(session)
    assert inspection.closed_at == T0 + 6 * H
    assert xray.stage.code == "xray_scan"
    assert xray.department.code == "customs_xray"
    assert xray.closed_at is None


def test_removing_a_target_closes_its_open_alerts(client, session):
    number = red_container(client)
    client.patch("/stages/valuation", json={"target_minutes": 60})
    record(client, number, "valuation", "enter", T0)
    run_check(session, T0 + 2 * H, None)
    client.patch("/stages/valuation", json={"target_minutes": None})
    run_check(session, T0 + 3 * H, None)
    (alert,) = alerts(session)
    assert (alert.closed_at, alert.close_reason) == (T0 + 3 * H, "no_longer_due")


def test_free_storage_alert_lives_until_gate_out(client, session):
    number = create_container(client)["number"]
    policy = StoragePolicy(free_days=3, warning_days=1)
    record(client, number, "discharge_and_yard", "enter", T0)
    record(client, number, "discharge_and_yard", "exit", T0 + 10 * H)

    assert run_check(session, T0 + 1 * D, policy).opened == 0
    assert run_check(session, T0 + 2 * D + H, policy).opened == 1
    (alert,) = alerts(session)
    assert alert.kind is AlertKind.FREE_STORAGE_ENDING
    assert alert.department.code == "terminal_operator"
    assert alert.due_at == T0 + 3 * D

    record(client, number, "gate_out", "enter", T0 + 4 * D)
    record(client, number, "gate_out", "exit", T0 + 4 * D + H)
    assert run_check(session, T0 + 5 * D, policy).closed == 1
    (alert,) = alerts(session)
    assert (alert.closed_at, alert.close_reason) == (T0 + 4 * D + H, "gated_out")


def test_storage_policy_from_settings():
    assert storage_policy(Settings(free_storage_days=0)) is None
    assert storage_policy(Settings(free_storage_days=5, storage_warning_days=2)) == (
        StoragePolicy(5, 2)
    )


# --- delays that started and ended between two checks (issue #12) ----------


def age_recordings(session) -> None:
    """Make every event so far look recorded long before the checks ran."""
    session.execute(text("UPDATE stage_events SET recorded_at = recorded_at - interval '1 day'"))


def test_visit_over_target_between_two_checks_is_stored_closed(client, session):
    number = red_container(client)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    run_check(session, T0, None)

    record(client, number, "physical_inspection", "enter", T0 + H)
    record(client, number, "physical_inspection", "exit", T0 + 7 * H)
    result = run_check(session, T0 + 8 * H, None)
    assert (result.opened, result.closed, result.missed) == (0, 0, 1)

    (alert,) = alerts(session)
    assert alert.kind is AlertKind.STAGE_OVER_TARGET
    assert alert.department.code == "customs_inspection"
    assert (alert.visit_entered_at, alert.opened_at) == (T0 + H, T0 + 5 * H)
    assert (alert.closed_at, alert.close_reason) == (T0 + 7 * H, "left_stage")
    assert alert.target_minutes == 240

    # It is in the closed alert history, like one a check saw open.
    listed = client.get("/alerts", params={"status": "closed"}).json()
    assert [(a["container_number"], a["stage_code"]) for a in listed] == [
        (number, "physical_inspection")
    ]

    # Running again stores nothing more.
    assert run_check(session, T0 + 9 * H, None).missed == 0
    assert len(alerts(session)) == 1


def test_inspection_and_xray_missed_between_checks_each_get_an_alert(client, session):
    number = red_container(client)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    client.patch("/stages/xray_scan", json={"target_minutes": 60})
    run_check(session, T0, None)

    record(client, number, "physical_inspection", "enter", T0 + H)
    record(client, number, "physical_inspection", "exit", T0 + 2 * H)
    start_scan(client, number, T0 + 3 * H)
    record(client, number, "xray_scan", "exit", T0 + 6 * H)
    assert run_check(session, T0 + 7 * H, None).missed == 1

    (alert,) = alerts(session)
    assert alert.stage.code == "xray_scan"
    assert alert.department.code == "customs_xray"
    assert alert.closed_at == T0 + 6 * H


def test_container_that_gated_out_between_checks_still_gets_its_alerts(client, session):
    number = create_container(client)["number"]
    client.patch("/stages/valuation", json={"target_minutes": 120})
    policy = StoragePolicy(free_days=3, warning_days=1)
    run_check(session, T0, policy)

    record(client, number, "discharge_and_yard", "enter", T0 + H)
    record(client, number, "discharge_and_yard", "exit", T0 + 2 * H)
    record(client, number, "valuation", "enter", T0 + 3 * H)
    record(client, number, "valuation", "exit", T0 + 8 * H)
    record(client, number, "gate_out", "enter", T0 + 2 * D + 6 * H)
    record(client, number, "gate_out", "exit", T0 + 2 * D + 7 * H)
    assert run_check(session, T0 + 3 * D, policy).missed == 2

    over, storage = sorted(alerts(session), key=lambda a: a.opened_at)
    assert (over.stage.code, over.closed_at) == ("valuation", T0 + 8 * H)
    assert storage.kind is AlertKind.FREE_STORAGE_ENDING
    assert storage.opened_at == T0 + 2 * D + H
    assert (storage.closed_at, storage.close_reason) == (T0 + 2 * D + 7 * H, "gated_out")


def test_the_first_check_does_not_back_fill_history(client, session):
    number = red_container(client)
    record(client, number, "physical_inspection", "enter", T0)
    record(client, number, "physical_inspection", "exit", T0 + 9 * H)
    age_recordings(session)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})

    assert run_check(session, T0 + 10 * H, None).missed == 0
    # Nor does a later one: that exit is older than the first check, both by
    # when it happened and by when it was recorded.
    assert run_check(session, T0 + 11 * H, None).missed == 0
    assert alerts(session) == []


def test_exit_recorded_late_is_caught_by_the_next_check(client, session):
    number = red_container(client)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    run_check(session, T0 + 10 * H, None)
    # The previous run happened a day ago; the events below are recorded now,
    # although they happened before that run's moment.
    session.execute(text("UPDATE alert_checks SET ran_at = ran_at - interval '1 day'"))

    record(client, number, "physical_inspection", "enter", T0)
    record(client, number, "physical_inspection", "exit", T0 + 6 * H)
    assert run_check(session, T0 + 11 * H, None).missed == 1
    (alert,) = alerts(session)
    assert alert.closed_at == T0 + 6 * H


def test_each_check_is_logged(client, session):
    number = red_container(client)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    record(client, number, "physical_inspection", "enter", T0)
    run_check(session, T0 + 5 * H, None)
    record(client, number, "physical_inspection", "exit", T0 + 6 * H)
    run_check(session, T0 + 7 * H, None)

    session.expire_all()
    runs = list(session.scalars(select(AlertCheck).order_by(AlertCheck.id)))
    assert [(r.checked_at, r.opened, r.closed, r.missed) for r in runs] == [
        (T0 + 5 * H, 1, 0, 0),
        (T0 + 7 * H, 0, 1, 0),
    ]


def test_five_minute_scan_target_ignores_the_wait_in_the_queue(client, session):
    # The targets of a new installation, nothing set by hand.
    number = create_container(client)["number"]
    record(client, number, "physical_inspection", "enter", T0)
    record(client, number, "physical_inspection", "exit", T0 + H)
    start = T0 + 9 * H
    minute = timedelta(minutes=1)
    start_scan(client, number, start, queued_at=T0 + H)

    assert run_check(session, start - minute, None).opened == 0  # eight hours in the queue
    assert run_check(session, start + 5 * minute, None).opened == 0
    assert run_check(session, start + 6 * minute, None).opened == 1
    alert = session.scalars(select(Alert)).one()
    assert (alert.stage.code, alert.target_minutes) == ("xray_scan", 5)
    assert alert.visit_entered_at == start
    assert alert.due_at == start + 5 * minute


def test_each_run_also_deletes_login_tokens_that_ended_long_ago(session, make_user, monkeypatch):
    monkeypatch.setattr(alert_job, "SessionLocal", lambda: nullcontext(session))
    user, _ = make_user()
    _, ended = issue_token(session, user, -(KEEP_ENDED_TOKENS + D))
    session.commit()
    ended_id = ended.id

    alert_job.check_once(Settings(_env_file=None, smtp_host=None))

    left = list(session.scalars(select(AccessToken.id).where(AccessToken.user_id == user.id)))
    assert ended_id not in left
    assert len(left) == 1  # the login that is still valid


def test_a_failing_token_cleanup_does_not_undo_the_alert_check(session, monkeypatch):
    monkeypatch.setattr(alert_job, "SessionLocal", lambda: nullcontext(session))

    def fail(*args):
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(alert_job, "delete_ended_tokens", fail)
    with pytest.raises(RuntimeError, match="cleanup failed"):
        alert_job.check_once(Settings(_env_file=None, smtp_host=None))
    session.rollback()
    assert len(list(session.scalars(select(AlertCheck)))) == 1
