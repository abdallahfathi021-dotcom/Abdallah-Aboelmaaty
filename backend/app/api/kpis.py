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
from app.kpi_queries import (
    Period,
    agency_times,
    over_target_counts,
    pending_agency_reviews,
    release_report,
    xray_hits,
)
from app.kpis import Summary
from app.models import Agency, Department, Lane, Stage, UserRole
from app.schemas import (
    KpiAgencyOut,
    KpiDepartmentOut,
    KpiLaneOut,
    KpiReportOut,
    KpiStageOut,
    KpiSummaryOut,
    KpiXrayHitsOut,
)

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

    agencies = list(session.scalars(select(Agency).order_by(Agency.id)))

    period = Period(period_start, period_end, lane)
    report = release_report(session, period, stages)
    by_agency = agency_times(session, period, agencies)
    pending_by_agency = pending_agency_reviews(session, agencies, lane)
    hits = xray_hits(session, period, stages)
    over_by_stage = over_target_counts(session, stages, now, lane)
    over_by_department: dict[str, int] = defaultdict(int)
    for s in stages:
        over_by_department[s.department.code] += over_by_stage.get(s.code, 0)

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
                over_target_now=over_by_stage.get(s.code, 0),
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
        agencies=[
            KpiAgencyOut(
                agency_code=a.code,
                agency_name=a.name,
                agency_name_ar=a.name_ar,
                reviews=_summary_out(by_agency[a.code]),
                pending_now=pending_by_agency[a.code],
            )
            for a in agencies
        ],
        xray_hits=[
            KpiXrayHitsOut(
                endorsement=endorsement,
                checked=h.checked,
                violations=h.violations,
                rate=None if h.rate is None else round(h.rate, 4),
                without_result=h.without_result,
            )
            for endorsement, h in hits.items()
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
        over_target_now=sum(over_by_stage.values()),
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
    for a in report.agencies:
        row("agency", a.agency_code, a.reviews)
    for k in report.lanes:
        row("lane", k.lane or "unassigned", k.total_release, f"{k.share:.4f}")
    for h in report.xray_hits:
        # The rate goes in the share column, over the returns counted.
        rate = "" if h.rate is None else f"{h.rate:.4f}"
        writer.writerow(["xray_hit_rate", h.endorsement, h.checked, rate, "", ""])
        if h.without_result:
            writer.writerow(
                ["xray_return_without_result", h.endorsement, h.without_result, "", "", ""]
            )
    for s in report.stages:
        if s.over_target_now:
            writer.writerow(["over_target_now", s.stage_code, s.over_target_now, "", "", ""])
    for a in report.agencies:
        if a.pending_now:
            writer.writerow(["agency_pending_now", a.agency_code, a.pending_now, "", "", ""])

    filename = f"release-times_{report.start}_{report.end}.csv"
    return Response(
        buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
