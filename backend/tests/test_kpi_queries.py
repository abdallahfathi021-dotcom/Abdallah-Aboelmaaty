"""The SQL KPI report gives the same answers as the reference in ``app.kpis``.

All containers are synthetic: the demo loader's, plus random paths with the
cases the demo does not have (parallel stages, repeat visits, events at the
same instant, missing stages, several declarations).
"""

import random
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.kpi_queries import (
    Period,
    agency_times,
    over_target_counts,
    pending_agency_reviews,
    release_report,
    xray_hits,
)
from app.kpis import (
    ContainerHistory,
    ReviewSpan,
    Summary,
    build_report,
    over_target_now,
)
from app.kpis import agency_times as reference_agency_times
from app.kpis import xray_hits as reference_xray_hits
from app.lanes import container_lane
from app.models import (
    Agency,
    AgencyReview,
    Container,
    Declaration,
    EventType,
    InspectionResult,
    Lane,
    Shipment,
    Stage,
    StageEvent,
    XrayEndorsement,
)
from app.seed_demo import seed
from app.transitions import LoggedEvent
from tests.helpers import new_container_number

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
NOW = T0 + timedelta(days=30)
LANES = [None, *Lane]
# Free text and nothing at all are what events from before the rules carry.
OUTCOMES = {
    "xray_scan": [*XrayEndorsement, "old free text", None],
    "physical_inspection": [*InspectionResult, "old free text", None],
}


def all_stages(session) -> list[Stage]:
    return list(
        session.scalars(
            select(Stage).options(selectinload(Stage.department)).order_by(Stage.sequence)
        )
    )


def load_histories(session, lane: Lane | None = None) -> list[ContainerHistory]:
    """Every container's full history, the way the report was computed before SQL."""
    events: dict[int, list[LoggedEvent]] = defaultdict(list)
    for container_id, *logged in session.execute(
        select(
            StageEvent.container_id,
            Stage.code,
            StageEvent.event_type,
            StageEvent.occurred_at,
            StageEvent.outcome,
        )
        .join(Stage, StageEvent.stage_id == Stage.id)
        .order_by(StageEvent.id)
    ):
        events[container_id].append(LoggedEvent(*logged))
    histories = []
    for container in session.scalars(select(Container)):
        container_declarations = container.shipment.declarations if container.shipment else []
        lodged = min((d.lodged_at for d in container_declarations if d.lodged_at), default=None)
        governing = container_lane(container)
        if lane is None or governing is lane:
            histories.append(
                ContainerHistory(container.id, governing, lodged, events[container.id])
            )
    return histories


def assert_same_as_reference(session, start: datetime, end: datetime, lane: Lane | None):
    stages = all_stages(session)
    expected = build_report(
        load_histories(session, lane),
        start=start,
        end=end,
        stage_departments={s.code: s.department.code for s in stages},
    )
    actual = release_report(session, Period(start, end, lane), stages)
    assert actual == expected
    return actual


def add_random_container(session, rng: random.Random, stages: list[Stage]) -> None:
    """A path that keeps enter and exit alternating per stage, and little else."""
    shipment = None
    if rng.random() < 0.9:
        number = new_container_number()
        shipment = Shipment(bill_of_lading=f"TESTBL{number}")
        for i in range(rng.randint(0, 3)):
            lodged_at = T0 + timedelta(hours=rng.randint(-72, 200))
            shipment.declarations.append(
                Declaration(
                    number=f"TESTDECL{number}{i}",
                    lane=rng.choice(LANES),
                    lodged_at=rng.choice([None, lodged_at]),
                )
            )
    container = Container(number=new_container_number(), shipment=shipment)
    session.add(container)
    session.flush()

    log: list[tuple[datetime, Stage, EventType]] = []
    for stage in rng.sample(stages, rng.randint(1, len(stages))):
        # Whole hours, so that events often fall on the same instant.
        clock = T0 + timedelta(hours=rng.randint(0, 200))
        for _ in range(1 if stage.code == "gate_out" else rng.randint(1, 3)):
            log.append((clock, stage, EventType.ENTER))
            if rng.random() < 0.15:
                break  # still there
            clock += timedelta(hours=rng.randint(0, 30), microseconds=rng.choice([0, 0, 333_333]))
            log.append((clock, stage, EventType.EXIT))
            clock += timedelta(hours=rng.randint(0, 30))
    # Not recorded in time order across stages: departments record on their own.
    session.add_all(
        StageEvent(
            container_id=container.id,
            stage_id=stage.id,
            event_type=event_type,
            occurred_at=at,
            outcome=rng.choice(OUTCOMES.get(stage.code, [None])) if event_type == "exit" else None,
        )
        for at, stage, event_type in log
    )
    session.flush()


@pytest.mark.parametrize("lane", LANES)
def test_demo_containers(session, lane):
    seed(session, 150, random.Random(17), NOW, history_days=40)
    whole = assert_same_as_reference(session, NOW - timedelta(days=60), NOW, lane)
    week = assert_same_as_reference(
        session, NOW - timedelta(days=14), NOW - timedelta(days=7), lane
    )
    # The comparison means nothing on an empty report.
    assert whole.total_release.count > week.total_release.count > 0
    if lane in (None, Lane.RED):
        assert whole.stages["physical_inspection"].count > whole.stages["xray_scan"].count > 0


@pytest.mark.parametrize("seed_number", range(4))
def test_random_paths(session, seed_number):
    rng = random.Random(seed_number)
    stages = all_stages(session)
    for _ in range(60):
        add_random_container(session, rng, stages)
    whole = assert_same_as_reference(session, T0, NOW, None)
    assert whole.total_release.count > 0
    assert whole.waiting.count == whole.total_release.count
    for lane in LANES:
        assert_same_as_reference(session, T0 + timedelta(hours=60), T0 + timedelta(hours=130), lane)


def test_no_containers(session):
    report = assert_same_as_reference(session, T0, NOW, None)
    assert report.total_release == Summary(0, None, None)
    assert report.lanes == []


@pytest.mark.parametrize("lane", LANES)
def test_over_target_counts(session, lane):
    stages = all_stages(session)
    rng = random.Random(5)
    for _ in range(60):
        add_random_container(session, rng, stages)
    now = T0 + timedelta(hours=150)
    for stage in stages:
        stage.target_minutes = rng.choice([None, 5, 60 * 24, 60 * 100])
    session.flush()

    targets = {s.code: s.target_minutes for s in stages if s.target_minutes}
    expected = dict.fromkeys(targets, 0)
    histories = load_histories(session, lane)
    for item in over_target_now(((h.container_id, h.events) for h in histories), targets, now):
        expected[item.stage_code] += 1
    assert over_target_counts(session, stages, now, lane) == expected
    assert sum(expected.values()) > 0


def test_a_visit_exactly_at_its_target_is_not_over_it(session):
    stages = {s.code: s for s in all_stages(session)}
    scan = stages["xray_scan"]
    assert scan.target_minutes == 5
    container = Container(number=new_container_number())
    session.add(container)
    session.flush()
    session.add(
        StageEvent(
            container_id=container.id, stage=scan, event_type=EventType.ENTER, occurred_at=T0
        )
    )
    session.flush()
    at_target = T0 + timedelta(minutes=5)
    assert over_target_counts(session, [scan], at_target) == {"xray_scan": 0}
    assert over_target_counts(session, [scan], at_target + timedelta(seconds=1)) == {"xray_scan": 1}


@pytest.mark.parametrize("lane", LANES)
def test_agency_times(session, lane):
    seed(session, 200, random.Random(23), NOW, history_days=40)
    agencies = list(session.scalars(select(Agency).order_by(Agency.id)))
    reviews = [
        r
        for r in session.scalars(select(AgencyReview))
        if lane is None or container_lane(r.container) is lane
    ]
    spans = [ReviewSpan(r.agency.code, r.sampled_at, r.decided_at) for r in reviews]
    codes = [a.code for a in agencies]
    for start, end in (
        (NOW - timedelta(days=60), NOW),
        (NOW - timedelta(days=14), NOW - timedelta(days=7)),
    ):
        actual = agency_times(session, Period(start, end, lane), agencies)
        assert actual == reference_agency_times(spans, start=start, end=end, agencies=codes)
    if lane in (None, Lane.RED):
        assert sum(summary.count for summary in actual.values()) > 0

    pending = pending_agency_reviews(session, agencies, lane)
    assert pending == {c: sum(r.agency.code == c and r.is_pending for r in reviews) for c in codes}
    if lane is None:
        assert sum(pending.values()) > 0


@pytest.mark.parametrize("lane", LANES)
def test_xray_hits(session, lane):
    rng = random.Random(11)
    stages = all_stages(session)
    seed(session, 200, rng, NOW, history_days=40)
    for _ in range(200):
        add_random_container(session, rng, stages)
    # Without statistics on these new rows PostgreSQL may pick a plan that
    # takes minutes. In use, autovacuum keeps them.
    session.flush()
    session.execute(text("ANALYZE stage_events"))
    events = [h.events for h in load_histories(session, lane)]
    for start, end in (
        (T0 + timedelta(hours=60), T0 + timedelta(hours=130)),
        (NOW - timedelta(days=60), NOW),
    ):
        actual = xray_hits(session, Period(start, end, lane), stages)
        assert actual == reference_xray_hits(events, start=start, end=end)
    # The comparison means nothing if no return was found in the whole period.
    if lane is None:
        assert all(h.violations and h.no_violations for h in actual.values())
        assert all(h.without_result for h in actual.values())
