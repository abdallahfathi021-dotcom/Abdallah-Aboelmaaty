"""The release-time KPI report, computed by PostgreSQL.

``app.kpis`` defines the measures and computes them from container histories
in memory. This module gives the same answers with SQL aggregates, so that a
year of containers does not have to be loaded into Python for one report. The
tests compare the two on the same data; a change to a measure belongs in both.

The queries rely on what the transition rules (``app.transitions``)
guarantee: enter and exit alternate per container and stage. So the event
before an exit, in the same stage, is the entry of that visit. Events at the
same instant are ordered by id, the order they were recorded.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import (
    ColumnElement,
    Double,
    and_,
    case,
    cast,
    extract,
    func,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.orm import Session, aliased

from app.boards import BoardFilter, open_visits
from app.kpis import (
    DECLARATION_STAGE,
    DISCHARGE_STAGE,
    LANE_ORDER,
    RELEASE_STAGE,
    RETURN_ENDORSEMENTS,
    LaneKpi,
    Report,
    Summary,
    XrayHits,
)
from app.lanes import governing_lane, has_lane
from app.models import (
    Agency,
    AgencyReview,
    Container,
    Declaration,
    EventType,
    InspectionResult,
    Lane,
    Stage,
    StageEvent,
    XrayEndorsement,
)
from app.transitions import FINAL_STAGE, INSPECTION_STAGE, XRAY_STAGE


@dataclass(frozen=True)
class Period:
    """Events in ``[start, end)``, for one lane or for all of them."""

    start: datetime
    end: datetime
    lane: Lane | None = None

    def contains(self, moment: ColumnElement[datetime]) -> ColumnElement[bool]:
        return and_(moment >= self.start, moment < self.end)


def _seconds(start: ColumnElement[datetime], end: ColumnElement[datetime]) -> ColumnElement[float]:
    return cast(extract("epoch", end - start), Double)


def _summary_columns(seconds: ColumnElement[float]) -> list[ColumnElement]:
    """Count, median and 90th percentile. NULLs are containers without the measure."""
    return [
        func.count(seconds),
        func.percentile_cont(0.5).within_group(seconds),
        func.percentile_cont(0.9).within_group(seconds),
    ]


def _summary(count: int, median: float | None, p90: float | None) -> Summary:
    if median is None or p90 is None:
        return Summary(0, None, None)
    return Summary(count, timedelta(seconds=median), timedelta(seconds=p90))


def _visit_summaries(
    session: Session, period: Period, stages: Sequence[Stage]
) -> tuple[dict[str, Summary], dict[str, Summary]]:
    """Time per finished visit, by stage code and by department code."""
    leave = aliased(StageEvent, name="leave")
    earlier = aliased(StageEvent, name="earlier")
    entry = (
        select(earlier.event_type, earlier.occurred_at)
        .where(
            earlier.stage_id == leave.stage_id,
            earlier.container_id == leave.container_id,
            tuple_(earlier.occurred_at, earlier.id) < tuple_(leave.occurred_at, leave.id),
        )
        .order_by(earlier.occurred_at.desc(), earlier.id.desc())
        .limit(1)
        .lateral("entry")
    )
    query = (
        select(
            leave.stage_id,
            Stage.department_id,
            *_summary_columns(_seconds(entry.c.occurred_at, leave.occurred_at)),
        )
        .select_from(leave)
        .join(entry, true())
        .join(Stage, Stage.id == leave.stage_id)
        .where(
            leave.event_type == EventType.EXIT,
            period.contains(leave.occurred_at),
            entry.c.event_type == EventType.ENTER,
        )
        .group_by(func.grouping_sets(leave.stage_id, Stage.department_id))
    )
    if period.lane is not None:
        query = query.join(Container, Container.id == leave.container_id).where(
            has_lane(Container.shipment_id, period.lane)
        )

    by_stage_id: dict[int, Summary] = {}
    by_department_id: dict[int, Summary] = {}
    for stage_id, department_id, *values in session.execute(query):
        if stage_id is not None:
            by_stage_id[stage_id] = _summary(*values)
        else:
            by_department_id[department_id] = _summary(*values)

    nothing = Summary(0, None, None)
    return (
        {s.code: by_stage_id.get(s.id, nothing) for s in stages},
        {s.department.code: by_department_id.get(s.department_id, nothing) for s in stages},
    )


def _container_measures(period: Period, stage_ids: dict[str, int]):
    """One row per container released or gated out in the period, with its measures.

    A measure is NULL when the container does not have it, or when it counts
    in another period.
    """
    discharge, declaration, release, gate = (
        stage_ids[code] for code in (DISCHARGE_STAGE, DECLARATION_STAGE, RELEASE_STAGE, FINAL_STAGE)
    )
    measured = select(StageEvent.container_id).where(
        StageEvent.stage_id.in_([release, gate]),
        StageEvent.event_type == EventType.EXIT,
        period.contains(StageEvent.occurred_at),
    )
    if period.lane is not None:
        measured = measured.join(Container, Container.id == StageEvent.container_id).where(
            has_lane(Container.shipment_id, period.lane)
        )
    measured = measured.distinct().cte("measured")

    # The whole path of those containers, which can start long before the
    # period. After each event: in how many stages the container is, and when
    # the next event happens. In none, the time until then is waiting time.
    in_order = {
        "partition_by": StageEvent.container_id,
        "order_by": (StageEvent.occurred_at, StageEvent.id),
    }
    entered = StageEvent.event_type == EventType.ENTER
    path = (
        select(
            StageEvent.container_id,
            StageEvent.stage_id,
            StageEvent.event_type,
            StageEvent.occurred_at,
            func.sum(case((entered, 1), else_=-1)).over(**in_order, rows=(None, 0)).label("inside"),
            func.lead(StageEvent.occurred_at).over(**in_order).label("next_at"),
        )
        .join(measured, measured.c.container_id == StageEvent.container_id)
        .cte("path")
    )

    def first_entry(stage_id: int) -> ColumnElement[datetime]:
        return func.min(path.c.occurred_at).filter(
            path.c.stage_id == stage_id, path.c.event_type == EventType.ENTER
        )

    def last_exit(stage_id: int) -> ColumnElement[datetime]:
        return func.max(path.c.occurred_at).filter(
            path.c.stage_id == stage_id, path.c.event_type == EventType.EXIT
        )

    points = (
        select(
            path.c.container_id,
            first_entry(declaration).label("declared_at"),
            first_entry(discharge).label("discharged_at"),
            last_exit(release).label("released_at"),
            last_exit(gate).label("gated_out_at"),
        )
        .group_by(path.c.container_id)
        .cte("points")
    )
    # Both ends of the release window are events of the path, so each gap is
    # entirely inside it or entirely outside.
    waits = (
        select(path.c.container_id, func.sum(path.c.next_at - path.c.occurred_at).label("waited"))
        .join(points, points.c.container_id == path.c.container_id)
        .where(
            path.c.inside == 0,
            path.c.occurred_at >= points.c.discharged_at,
            path.c.next_at <= points.c.gated_out_at,
        )
        .group_by(path.c.container_id)
        .cte("waits")
    )
    declarations = (
        select(
            Declaration.shipment_id,
            governing_lane().label("lane"),
            func.min(Declaration.lodged_at).label("lodged_at"),
        )
        .group_by(Declaration.shipment_id)
        .cte("declarations_by_shipment")
    )

    gated_out = func.coalesce(period.contains(points.c.gated_out_at), False)
    lodged_at = func.coalesce(declarations.c.lodged_at, points.c.declared_at)

    def between(start, end, *when) -> ColumnElement[float | None]:
        return case((and_(*when, end >= start), _seconds(start, end)))

    return (
        select(
            declarations.c.lane,
            gated_out.label("gated_out"),
            between(points.c.discharged_at, points.c.gated_out_at, gated_out).label("total"),
            between(lodged_at, points.c.released_at, period.contains(points.c.released_at)).label(
                "customs"
            ),
            between(points.c.released_at, points.c.gated_out_at, gated_out).label("post"),
            case(
                (
                    and_(gated_out, points.c.gated_out_at >= points.c.discharged_at),
                    func.coalesce(cast(extract("epoch", waits.c.waited), Double), 0.0),
                )
            ).label("waiting"),
        )
        .select_from(points)
        .join(Container, Container.id == points.c.container_id)
        .outerjoin(waits, waits.c.container_id == points.c.container_id)
        .outerjoin(declarations, declarations.c.shipment_id == Container.shipment_id)
        .cte("measures")
    )


def release_report(session: Session, period: Period, stages: Sequence[Stage]) -> Report:
    """The same report as :func:`app.kpis.build_report`, for events in the period.

    ``stages`` are all stages in order, with their departments.
    """
    by_stage, by_department = _visit_summaries(session, period, stages)

    m = _container_measures(period, {s.code: s.id for s in stages}).c
    rows = session.execute(
        select(
            func.grouping(m.lane),
            m.lane,
            func.count().filter(m.gated_out),
            *_summary_columns(m.total),
            *_summary_columns(m.customs),
            *_summary_columns(m.post),
            *_summary_columns(m.waiting),
        ).group_by(func.grouping_sets(tuple_(m.lane), tuple_()))
    ).all()

    # The empty grouping set always gives one row, even for no containers.
    (_, _, gated_out, *overall) = next(row for row in rows if row[0] == 1)
    total, customs, post, waiting = (_summary(*overall[i : i + 3]) for i in range(0, 12, 3))
    per_lane = {row[1]: (row[2], _summary(*row[3:6])) for row in rows if row[0] == 0}

    return Report(
        total_release=total,
        customs_release=customs,
        post_release=post,
        waiting=waiting,
        stages=by_stage,
        departments=by_department,
        lanes=[
            LaneKpi(lane, per_lane[lane][0], per_lane[lane][0] / gated_out, per_lane[lane][1])
            for lane in LANE_ORDER
            if lane in per_lane and per_lane[lane][0]
        ],
    )


def agency_times(
    session: Session, period: Period, agencies: Sequence[Agency]
) -> dict[str, Summary]:
    """The same as :func:`app.kpis.agency_times`, for decisions in the period."""
    query = (
        select(
            AgencyReview.agency_id,
            *_summary_columns(_seconds(AgencyReview.sampled_at, AgencyReview.decided_at)),
        )
        .where(period.contains(AgencyReview.decided_at))
        .group_by(AgencyReview.agency_id)
    )
    if period.lane is not None:
        query = query.join(Container, Container.id == AgencyReview.container_id).where(
            has_lane(Container.shipment_id, period.lane)
        )
    by_id = {agency_id: _summary(*values) for agency_id, *values in session.execute(query)}
    return {a.code: by_id.get(a.id, Summary(0, None, None)) for a in agencies}


def pending_agency_reviews(
    session: Session, agencies: Sequence[Agency], lane: Lane | None = None
) -> dict[str, int]:
    """Per agency code, how many reviews wait for its decision right now."""
    query = (
        select(AgencyReview.agency_id, func.count())
        .where(AgencyReview.decided_at.is_(None))
        .group_by(AgencyReview.agency_id)
    )
    if lane is not None:
        query = query.join(Container, Container.id == AgencyReview.container_id).where(
            has_lane(Container.shipment_id, lane)
        )
    counts = dict(session.execute(query).all())
    return {a.code: counts.get(a.id, 0) for a in agencies}


def xray_hits(
    session: Session, period: Period, stages: Sequence[Stage]
) -> dict[XrayEndorsement, XrayHits]:
    """The same as :func:`app.kpis.xray_hits`, for returns that ended in the period.

    An inspection exit ends a return when the container's last event before it,
    among endorsed scans and inspection exits, is a scan that sent it back.
    """
    stage_ids = {s.code: s.id for s in stages}
    leave = aliased(StageEvent, name="leave")
    earlier = aliased(StageEvent, name="earlier")
    previous = (
        select(earlier.stage_id, earlier.outcome)
        .where(
            earlier.container_id == leave.container_id,
            earlier.event_type == EventType.EXIT,
            or_(
                earlier.stage_id == stage_ids[INSPECTION_STAGE],
                and_(
                    earlier.stage_id == stage_ids[XRAY_STAGE],
                    earlier.outcome.in_([e.value for e in XrayEndorsement]),
                ),
            ),
            tuple_(earlier.occurred_at, earlier.id) < tuple_(leave.occurred_at, leave.id),
        )
        .order_by(earlier.occurred_at.desc(), earlier.id.desc())
        .limit(1)
        .lateral("previous")
    )
    violations = func.count().filter(leave.outcome == InspectionResult.VIOLATION_FOUND.value)
    clean = func.count().filter(leave.outcome == InspectionResult.NO_VIOLATION_FOUND.value)
    query = (
        select(previous.c.outcome, violations, clean, func.count() - violations - clean)
        .select_from(leave)
        .join(previous, true())
        .where(
            leave.stage_id == stage_ids[INSPECTION_STAGE],
            leave.event_type == EventType.EXIT,
            period.contains(leave.occurred_at),
            previous.c.stage_id == stage_ids[XRAY_STAGE],
            previous.c.outcome.in_([e.value for e in RETURN_ENDORSEMENTS]),
        )
        .group_by(previous.c.outcome)
    )
    if period.lane is not None:
        query = query.join(Container, Container.id == leave.container_id).where(
            has_lane(Container.shipment_id, period.lane)
        )
    found = {outcome: XrayHits(*counts) for outcome, *counts in session.execute(query)}
    return {e: found.get(e.value, XrayHits()) for e in RETURN_ENDORSEMENTS}


def over_target_counts(
    session: Session, stages: Sequence[Stage], now: datetime, lane: Lane | None = None
) -> dict[str, int]:
    """Per stage code, how many containers have been in it longer than its target.

    The counts of :func:`app.kpis.over_target_now`. Stages without a target
    are left out.
    """
    deadlines = {
        s: now - timedelta(minutes=s.target_minutes) for s in stages if s.target_minutes is not None
    }
    if not deadlines:
        return {}
    visits = open_visits(BoardFilter([s.id for s in deadlines], lane=lane))
    counts = dict(
        session.execute(
            select(visits.c.stage_id, func.count())
            .where(
                or_(
                    *(
                        and_(visits.c.stage_id == s.id, visits.c.entered_at < deadline)
                        for s, deadline in deadlines.items()
                    )
                )
            )
            .group_by(visits.c.stage_id)
        ).all()
    )
    return {s.code: counts.get(s.id, 0) for s in deadlines}
