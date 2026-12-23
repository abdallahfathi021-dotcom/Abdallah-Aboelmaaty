import csv
import io
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import SessionDep, require_role
from app.boards import day_bounds
from app.config import get_settings
from app.kpis import ContainerHistory, Summary, build_report, over_target_now
from app.lanes import container_lane
from app.models import (
    Container,
    Department,
    EventType,
    Lane,
    Shipment,
    Stage,
    StageEvent,
    UserRole,
)
from app.schemas import (
    KpiDepartmentOut,
    KpiLaneOut,
    KpiReportOut,
    KpiStageOut,
    KpiSummaryOut,
)
from app.transitions import LoggedEvent

# The reports are for supervisors (and admins).
router = APIRouter(
    tags=["kpis"], dependencies=[Depends(require_role(UserRole.SUPERVISOR, UserRole.ADMIN))]
)

MAX_PERIOD_DAYS = 366

StartQuery = Annotated[
    date | None,
    Query(description="First day of the period, at the port. Defaults to 6 days before end."),
]
EndQuery = Annotated[
    date | None,
    Query(description="Last day of the period, inclusive. Defaults to today at the port."),
]


def _summary_out(summary: Summary) -> KpiSummaryOut:
    def seconds(value: timedelta | None) -> int | None:
        return None if value is None else round(value.total_seconds())

    return KpiSummaryOut(
        count=summary.count,
        median_seconds=seconds(summary.median),
        p90_seconds=seconds(summary.p90),
    )


def _events_by_container(session: Session, query) -> dict[int, list[LoggedEvent]]:
    events: dict[int, list[LoggedEvent]] = defaultdict(list)
    for container_id, stage_code, event_type, occurred_at in session.execute(query):
        events[container_id].append(LoggedEvent(stage_code, event_type, occurred_at))
    return events


def _event_rows():
    return select(
        StageEvent.container_id, Stage.code, StageEvent.event_type, StageEvent.occurred_at
    ).join(Stage, StageEvent.stage_id == Stage.id)


def build_kpi_report(
    session: Session, start: date | None, end: date | None, lane: Lane | None
) -> KpiReportOut:
    tz = ZoneInfo(get_settings().port_timezone)
    now = datetime.now(UTC)
    end = end or now.astimezone(tz).date()
    start = start or end - timedelta(days=6)
    if start > end:
        raise HTTPException(422, "start is after end")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise HTTPException(
            422,
            f"the period can be at most {MAX_PERIOD_DAYS} days",
        )
    period_start, _ = day_bounds(start, tz)
    _, period_end = day_bounds(end, tz)

    stages = list(
        session.scalars(
            select(Stage).options(selectinload(Stage.department)).order_by(Stage.sequence)
        )
    )
    departments = list(session.scalars(select(Department).order_by(Department.id)))

    # Every KPI ends with an exit event, so only containers with an exit in
    # the period are measured. Their whole history is loaded, because a
    # measure can start long before the period does.
    in_period = (
        select(StageEvent.container_id)
        .where(StageEvent.event_type == EventType.EXIT)
        .where(StageEvent.occurred_at >= period_start, StageEvent.occurred_at < period_end)
        .distinct()
    )
    measured = _events_by_container(
        session, _event_rows().where(StageEvent.container_id.in_(in_period))
    )

    # Containers over target right now: only the stages that have a target.
    targets = {s.code: s.target_minutes for s in stages if s.target_minutes is not None}
    current = (
        _events_by_container(session, _event_rows().where(Stage.code.in_(targets)))
        if targets
        else {}
    )

    containers = {
        c.id: c
        for c in session.scalars(
            select(Container)
            .where(Container.id.in_(set(measured) | set(current)))
            .options(selectinload(Container.shipment).selectinload(Shipment.declarations))
        )
    }
    lanes = {cid: container_lane(c) for cid, c in containers.items()}
    if lane is not None:
        measured = {cid: evs for cid, evs in measured.items() if lanes[cid] is lane}
        current = {cid: evs for cid, evs in current.items() if lanes[cid] is lane}

    def lodged_at(container: Container) -> datetime | None:
        if container.shipment is None:
            return None
        times = [d.lodged_at for d in container.shipment.declarations if d.lodged_at]
        return min(times, default=None)

    report = build_report(
        [
            ContainerHistory(cid, lanes[cid], lodged_at(containers[cid]), evs)
            for cid, evs in measured.items()
        ],
        start=period_start,
        end=period_end,
        stage_departments={s.code: s.department.code for s in stages},
    )
    over = over_target_now(current.items(), targets, now)
    over_by_stage = dict.fromkeys((s.code for s in stages), 0)
    for item in over:
        over_by_stage[item.stage_code] += 1
    over_by_department: dict[str, int] = defaultdict(int)
    for s in stages:
        over_by_department[s.department.code] += over_by_stage[s.code]

    return KpiReportOut(
        start=start,
        end=end,
        timezone=tz.key,
        lane=lane,
        as_of=now,
        total_release=_summary_out(report.total_release),
        customs_release=_summary_out(report.customs_release),
        post_release=_summary_out(report.post_release),
        waiting=_summary_out(report.waiting),
        stages=[
            KpiStageOut(
                stage_code=s.code,
                stage_name=s.name,
                stage_name_ar=s.name_ar,
                department_code=s.department.code,
                target_minutes=s.target_minutes,
                visits=_summary_out(report.stages[s.code]),
                over_target_now=over_by_stage[s.code],
            )
            for s in stages
        ],
        departments=[
            KpiDepartmentOut(
                department_code=d.code,
                department_name=d.name,
                department_name_ar=d.name_ar,
                visits=_summary_out(report.departments.get(d.code, Summary(0, None, None))),
                over_target_now=over_by_department[d.code],
            )
            for d in departments
        ],
        lanes=[
            KpiLaneOut(
                lane=k.lane,
                containers=k.containers,
                share=round(k.share, 4),
                total_release=_summary_out(k.total_release),
            )
            for k in report.lanes
        ],
        over_target_now=len(over),
    )


@router.get("/kpis/release-times", response_model=KpiReportOut)
def release_times(
    session: SessionDep,
    start: StartQuery = None,
    end: EndQuery = None,
    lane: Lane | None = None,
) -> KpiReportOut:
    """Median and 90th percentile release times for a period, by stage, department and lane.

    Days are calendar days at the port. A measure counts in the period its
    last event falls in: gate-out for total release time, the release
    permit for customs release time, the stage exit for stage time.
    ``over_target_now`` is a snapshot at the time of the request.
    """
    return build_kpi_report(session, start, end, lane)


def _hours(seconds: int | None) -> str:
    # Three decimals (3.6 s), so a scan of a few minutes is not rounded away.
    return "" if seconds is None else f"{seconds / 3600:.3f}"


@router.get(
    "/kpis/release-times.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
def release_times_csv(
    session: SessionDep,
    start: StartQuery = None,
    end: EndQuery = None,
    lane: Lane | None = None,
) -> Response:
    """The same report as a CSV file, one row per measure, times in hours."""
    report = build_kpi_report(session, start, end, lane)

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["measure", "group", "count", "share", "median_hours", "p90_hours"])

    def row(measure: str, group: str, summary: KpiSummaryOut, share: str = "") -> None:
        writer.writerow(
            [
                measure,
                group,
                summary.count,
                share,
                _hours(summary.median_seconds),
                _hours(summary.p90_seconds),
            ]
        )

    row("total_release", "all", report.total_release)
    row("customs_release", "all", report.customs_release)
    row("post_release", "all", report.post_release)
    row("waiting", "all", report.waiting)
    for s in report.stages:
        row("stage", s.stage_code, s.visits)
    for d in report.departments:
        row("department", d.department_code, d.visits)
    for k in report.lanes:
        row("lane", k.lane or "unassigned", k.total_release, f"{k.share:.4f}")
    for s in report.stages:
        if s.over_target_now:
            writer.writerow(["over_target_now", s.stage_code, s.over_target_now, "", "", ""])

    filename = f"release-times_{report.start}_{report.end}.csv"
    return Response(
        buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
