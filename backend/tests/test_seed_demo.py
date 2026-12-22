import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.dwell import build_timeline
from app.models import Container, Hold, ShipmentContact, StageEvent
from app.seed_demo import seed
from app.transitions import LoggedEvent, validate_event


def test_demo_data_follows_the_path_rules(session):
    now = datetime.now(UTC)
    before = session.scalar(select(func.count(Container.id)))
    assert seed(session, 60, random.Random(7), now) == 60
    assert session.scalar(select(func.count(Container.id))) == before + 60

    containers = session.scalars(select(Container).order_by(Container.id.desc()).limit(60))
    for container in containers:
        lane = container.shipment.declarations[0].lane
        holds = session.scalars(select(Hold).where(Hold.container_id == container.id)).all()
        history: list[LoggedEvent] = []
        for event in container.events:
            on_hold = any(
                h.raised_at <= event.occurred_at
                and (h.closed_at is None or h.closed_at > event.occurred_at)
                for h in holds
            )
            new = LoggedEvent(event.stage.code, event.event_type, event.occurred_at, event.outcome)
            validate_event(
                history,
                new,
                red_lane_only=event.stage.red_lane_only,
                lane=lane,
                now=now,
                has_open_hold=on_hold,
            )
            history.append(new)
        build_timeline(history, now)


def test_history_days_spreads_paths_over_a_longer_past(session):
    now = datetime.now(UTC)
    seed(session, 20, random.Random(3), now, history_days=120)
    containers = session.scalars(select(Container).order_by(Container.id.desc()).limit(20))
    starts = [c.events[0].occurred_at for c in containers if c.events]
    assert starts
    assert all(now - timedelta(days=120) <= start <= now - timedelta(days=1) for start in starts)
    # With a 120-day window, some paths start well before the default three weeks.
    assert any(start < now - timedelta(days=21) for start in starts)


def test_demo_data_has_returns_to_inspection_and_suspicion_holds(session):
    now = datetime.now(UTC)
    seed(session, 150, random.Random(11), now)
    outcomes = set(
        session.scalars(select(StageEvent.outcome).where(StageEvent.outcome.is_not(None)))
    )
    assert {"no_notes", "densities", "suspicion"} <= outcomes
    holds = session.scalars(select(Hold)).all()
    assert holds
    for hold in holds:
        assert hold.report_number.startswith("DEMO-")
        assert hold.raised_by_event.outcome == "suspicion"
        if hold.closed_at is not None:
            assert hold.movement_officer and hold.committee_members


def test_demo_contacts_can_never_receive_email(session):
    seed(session, 10, random.Random(5), datetime.now(UTC))
    emails = list(session.scalars(select(ShipmentContact.email)))
    assert emails
    assert all(email.endswith("@demo.invalid") for email in emails)
