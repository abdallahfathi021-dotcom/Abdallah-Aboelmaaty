"""``open_stage_visits`` must always say what the event log says."""

import random
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app import open_visits
from app.models import Container, EventType, OpenStageVisit, Stage, StageEvent
from app.open_visits import find_differences, rebuild
from app.seed_demo import seed
from tests.helpers import create_container, new_container_number, record

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


@pytest.fixture
def container(session) -> Container:
    container = Container(number=new_container_number())
    session.add(container)
    session.flush()
    return container


def stage(session, code: str) -> Stage:
    return session.scalar(select(Stage).where(Stage.code == code))


def add_event(session, container, code: str, event_type: EventType, when: datetime) -> StageEvent:
    event = StageEvent(
        container_id=container.id,
        stage_id=stage(session, code).id,
        event_type=event_type,
        occurred_at=when,
    )
    session.add(event)
    session.flush()
    return event


def open_now(session, container) -> list[tuple[str, int, datetime]]:
    rows = session.execute(
        select(Stage.code, OpenStageVisit.event_id, OpenStageVisit.entered_at)
        .join(Stage, Stage.id == OpenStageVisit.stage_id)
        .where(OpenStageVisit.container_id == container.id)
        .order_by(Stage.sequence)
    )
    return [tuple(row) for row in rows]


def test_recording_events_opens_and_closes_visits(client, session):
    number = create_container(client)["number"]
    container = session.scalar(select(Container).where(Container.number == number))
    assert record(client, number, "valuation", "enter", at(0)).status_code == 201
    ((code, _, entered_at),) = open_now(session, container)
    assert (code, entered_at) == ("valuation", at(0))

    assert record(client, number, "valuation", "exit", at(1)).status_code == 201
    assert open_now(session, container) == []

    assert record(client, number, "valuation", "enter", at(2)).status_code == 201
    ((_, _, entered_at),) = open_now(session, container)
    assert entered_at == at(2)


def test_an_event_recorded_late_does_not_replace_a_newer_one(session, container):
    newest = add_event(session, container, "valuation", EventType.ENTER, at(5))
    add_event(session, container, "valuation", EventType.ENTER, at(0))
    add_event(session, container, "valuation", EventType.EXIT, at(1))
    assert open_now(session, container) == [("valuation", newest.id, at(5))]


def test_events_at_the_same_instant_count_in_the_order_recorded(session, container):
    add_event(session, container, "valuation", EventType.ENTER, at(0))
    add_event(session, container, "valuation", EventType.EXIT, at(0))
    assert open_now(session, container) == []


def test_deleting_events_falls_back_to_the_one_before(session, container):
    first = add_event(session, container, "valuation", EventType.ENTER, at(0))
    leave = add_event(session, container, "valuation", EventType.EXIT, at(1))
    again = add_event(session, container, "valuation", EventType.ENTER, at(2))

    session.execute(delete(StageEvent).where(StageEvent.id == again.id))
    assert open_now(session, container) == []
    session.execute(delete(StageEvent).where(StageEvent.id == leave.id))
    assert open_now(session, container) == [("valuation", first.id, at(0))]
    session.execute(delete(StageEvent).where(StageEvent.id == first.id))
    assert open_now(session, container) == []


def test_changing_an_event_updates_the_stage_it_left_and_the_one_it_joined(session, container):
    event = add_event(session, container, "xray_scan", EventType.ENTER, at(0))
    queue = stage(session, "xray_queue")
    change = update(StageEvent).where(StageEvent.id == event.id)

    session.execute(change.values(stage_id=queue.id))
    assert open_now(session, container) == [("xray_queue", event.id, at(0))]
    session.execute(change.values(occurred_at=at(1)))
    assert open_now(session, container) == [("xray_queue", event.id, at(1))]
    session.execute(change.values(event_type=EventType.EXIT))
    assert open_now(session, container) == []


def test_matches_the_log_on_many_synthetic_paths(session):
    seed(session, 150, random.Random(5), datetime.now(UTC), history_days=30)
    assert session.scalars(select(OpenStageVisit)).first() is not None
    assert not find_differences(session)


def test_differences_are_found_and_rebuilt(session, container):
    add_event(session, container, "valuation", EventType.ENTER, at(0))
    # What restoring data with triggers disabled could do.
    session.execute(text("ALTER TABLE stage_events DISABLE TRIGGER stage_events_open_visit"))
    add_event(session, container, "valuation", EventType.EXIT, at(1))
    unseen = add_event(session, container, "agency_review", EventType.ENTER, at(2))
    session.execute(text("ALTER TABLE stage_events ENABLE TRIGGER stage_events_open_visit"))

    found = find_differences(session)
    assert [(v[1], v[3]) for v in found.extra] == [(stage(session, "valuation").id, at(0))]
    assert [(v[2], v[3]) for v in found.missing] == [(unseen.id, at(2))]

    assert rebuild(session) == 1
    assert not find_differences(session)
    assert open_now(session, container) == [("agency_review", unseen.id, at(2))]


def test_command_reports_and_fixes(session, container, monkeypatch, capsys):
    class SharedSession:
        """Hands the command the test's session, and leaves it open after."""

        def __enter__(self):
            return session

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(open_visits, "SessionLocal", SharedSession)
    add_event(session, container, "valuation", EventType.ENTER, at(0))
    assert open_visits.main([]) == 0

    session.execute(delete(OpenStageVisit))
    assert open_visits.main([]) == 1
    assert "1 missing" in capsys.readouterr().out
    assert open_visits.main(["--fix"]) == 0
    assert open_visits.main([]) == 0


def test_two_writers_at_once_leave_the_latest_event_in_charge(engine):
    """An enter and a later exit, recorded by transactions that overlap.

    Needs real commits, so it removes its own rows at the end.
    """
    with Session(engine) as setup:
        container = Container(number=new_container_number())
        setup.add(container)
        setup.commit()
        container_id, stage_id = container.id, stage(setup, "valuation").id

    def event(event_type: EventType, when: datetime) -> StageEvent:
        return StageEvent(
            container_id=container_id, stage_id=stage_id, event_type=event_type, occurred_at=when
        )

    def record_exit() -> None:
        with Session(engine) as second:
            second.add(event(EventType.EXIT, at(1)))
            second.commit()

    try:
        with Session(engine) as first:
            first.add(event(EventType.ENTER, at(0)))
            first.flush()
            writer = threading.Thread(target=record_exit)
            writer.start()
            # The second writer waits for the first instead of missing its event.
            writer.join(timeout=0.5)
            assert writer.is_alive()
            first.commit()
        writer.join(timeout=10)
        assert not writer.is_alive()
        with Session(engine) as check:
            assert check.scalars(select(OpenStageVisit)).all() == []
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(StageEvent).where(StageEvent.container_id == container_id))
            cleanup.execute(delete(Container).where(Container.id == container_id))
            cleanup.commit()
