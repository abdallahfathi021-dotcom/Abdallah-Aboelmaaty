import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.dwell import build_timeline
from app.models import Container
from app.seed_demo import seed
from app.transitions import LoggedEvent, validate_event


def test_demo_data_follows_the_path_rules(session):
    now = datetime.now(UTC)
    before = session.scalar(select(func.count(Container.id)))
    assert seed(session, 12, random.Random(7), now) == 12
    assert session.scalar(select(func.count(Container.id))) == before + 12

    containers = session.scalars(select(Container).order_by(Container.id.desc()).limit(12))
    for container in containers:
        lane = container.shipment.declarations[0].lane
        history: list[LoggedEvent] = []
        for event in container.events:
            new = LoggedEvent(event.stage.code, event.event_type, event.occurred_at, event.outcome)
            validate_event(
                history, new, red_lane_only=event.stage.red_lane_only, lane=lane, now=now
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
