from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app import boards
from app.api.deps import SessionDep
from app.boards import day_bounds
from app.config import get_settings
from app.dwell import build_visits
from app.lanes import container_lane
from app.models import Container, Department, Hold, Lane, Shipment, Stage, StageEvent
from app.route import came_from, expected_next
from app.schemas import (
    BoardContainerOut,
    BoardStageOut,
    DepartmentBoardOut,
    DepartmentOut,
    RouteStageOut,
)
from app.transitions import INSPECTION_STAGE, LoggedEvent, return_after_xray

router = APIRouter(tags=["dashboards"])


@router.get("/departments/{code}/containers", response_model=DepartmentBoardOut)
def department_board(
    code: str,
    session: SessionDep,
    lane: Lane | None = None,
    shipment_id: int | None = None,
    day: Annotated[
        date | None,
        Query(description="Day for the entered/left counts. Defaults to today at the port."),
    ] = None,
    limit: int = Query(default=100, ge=1, le=1000),
) -> DepartmentBoardOut:
    """Containers in the department's stages right now, longest wait first.

    The lane and shipment filters apply to the counts as well as to the list.
    """
    department = session.scalar(
        select(Department).where(Department.code == code).options(selectinload(Department.stages))
    )
    if department is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "department not found")

    tz = ZoneInfo(get_settings().port_timezone)
    now = datetime.now(UTC)
    day = day or now.astimezone(tz).date()
    day_start, day_end = day_bounds(day, tz)

    stages = sorted(department.stages, key=lambda s: s.sequence)
    by_id = {s.id: s for s in stages}

    result = boards.department_board(
        session,
        boards.BoardFilter([s.id for s in stages], lane=lane, shipment_id=shipment_id),
        day_start,
        day_end,
        limit,
    )

    listed = {v.container_id for v in result.visits}
    # Only the listed containers are loaded, to show their number and lane.
    containers = {
        c.id: c
        for c in session.scalars(
            select(Container)
            .where(Container.id.in_(listed))
            .options(selectinload(Container.shipment).selectinload(Shipment.declarations))
        )
    }

    # Every row says whether the container has an open hold.
    on_hold = set(
        session.scalars(
            select(Hold.container_id).where(Hold.container_id.in_(listed), Hold.closed_at.is_(None))
        )
    )
    # The full path of the listed containers, to show where each one came from
    # and is expected to go next.
    path = {
        s.code: s for s in session.scalars(select(Stage).options(selectinload(Stage.department)))
    }
    code_of = {s.id: s.code for s in path.values()}
    events: dict[int, list[LoggedEvent]] = defaultdict(list)
    for container_id, stage_id, event_type, occurred_at, outcome in session.execute(
        select(
            StageEvent.container_id,
            StageEvent.stage_id,
            StageEvent.event_type,
            StageEvent.occurred_at,
            StageEvent.outcome,
        )
        .where(StageEvent.container_id.in_(listed))
        .order_by(StageEvent.occurred_at, StageEvent.id)
    ):
        events[container_id].append(
            LoggedEvent(code_of[stage_id], event_type, occurred_at, outcome)
        )

    def route_stage(code: str | None) -> RouteStageOut | None:
        return RouteStageOut.model_validate(path[code]) if code else None

    def over_target(stage: Stage, dwell: timedelta) -> bool | None:
        if stage.target_minutes is None:
            return None
        return dwell > timedelta(minutes=stage.target_minutes)

    rows = []
    for item in result.visits:
        container = containers[item.container_id]
        stage = by_id[item.stage_id]
        dwell = item.dwell(now)
        log = events[container.id]
        lane_now = container_lane(container)
        visits = build_visits(log)
        visit = next(v for v in visits if v.is_open and v.stage_code == stage.code)
        previous = came_from(visits, visit)
        rows.append(
            BoardContainerOut(
                container_number=container.number,
                shipment_id=container.shipment_id,
                lane=lane_now,
                stage_code=stage.code,
                entered_at=item.entered_at,
                dwell_seconds=max(int(dwell.total_seconds()), 0),
                over_target=over_target(stage, dwell),
                after_xray=(
                    return_after_xray(log, item.entered_at)
                    if stage.code == INSPECTION_STAGE
                    else None
                ),
                open_hold=container.id in on_hold,
                came_from=route_stage(previous.stage_code if previous else None),
                expected_next=route_stage(
                    expected_next(log, visits, path.values(), lane_now, stage.code)
                ),
            )
        )

    return DepartmentBoardOut(
        department=DepartmentOut.model_validate(department),
        as_of=now,
        day=day,
        timezone=tz.key,
        stages=[
            BoardStageOut(
                stage_code=by_id[c.stage_id].code,
                stage_name=by_id[c.stage_id].name,
                stage_name_ar=by_id[c.stage_id].name_ar,
                target_minutes=by_id[c.stage_id].target_minutes,
                in_stage_now=c.in_stage_now,
                entered_on_day=c.entered_on_day,
                left_on_day=c.left_on_day,
            )
            for c in result.counts
        ],
        total_containers=result.total,
        containers=rows,
    )
