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
from app.lanes import container_lane
from app.models import Container, Department, Lane, Shipment, Stage
from app.schemas import BoardContainerOut, BoardStageOut, DepartmentBoardOut, DepartmentOut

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

    # Only the listed containers are loaded, to show their number and lane.
    containers = {
        c.id: c
        for c in session.scalars(
            select(Container)
            .where(Container.id.in_({v.container_id for v in result.visits}))
            .options(selectinload(Container.shipment).selectinload(Shipment.declarations))
        )
    }

    def over_target(stage: Stage, dwell: timedelta) -> bool | None:
        if stage.target_hours is None:
            return None
        return dwell > timedelta(hours=stage.target_hours)

    rows = []
    for item in result.visits:
        container = containers[item.container_id]
        stage = by_id[item.stage_id]
        dwell = item.dwell(now)
        rows.append(
            BoardContainerOut(
                container_number=container.number,
                shipment_id=container.shipment_id,
                lane=container_lane(container),
                stage_code=stage.code,
                entered_at=item.entered_at,
                dwell_seconds=max(int(dwell.total_seconds()), 0),
                over_target=over_target(stage, dwell),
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
                target_hours=by_id[c.stage_id].target_hours,
                in_stage_now=c.in_stage_now,
                entered_on_day=c.entered_on_day,
                left_on_day=c.left_on_day,
            )
            for c in result.counts
        ],
        total_containers=result.total,
        containers=rows,
    )
