import random
from datetime import UTC, datetime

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
            new = LoggedEvent(event.stage.code, event.event_type, event.occurred_at)
            validate_event(
                history, new, red_lane_only=event.stage.red_lane_only, lane=lane, now=now
            )
            history.append(new)
        build_timeline(history, now)
