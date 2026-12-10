from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import SessionDep
from app.boards import day_bounds, open_visits, stage_counts
from app.config import get_settings
from app.lanes import container_lane
from app.models import Container, Department, Lane, Shipment, Stage, StageEvent
from app.schemas import BoardContainerOut, BoardStageOut, DepartmentBoardOut, DepartmentOut
from app.transitions import LoggedEvent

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
    by_code = {s.code: s for s in stages}

    # Only the department's own stages matter: whether a visit is open depends
    # on that stage's events alone.
    query = (
        select(StageEvent.container_id, Stage.code, StageEvent.event_type, StageEvent.occurred_at)
        .join(Stage, StageEvent.stage_id == Stage.id)
        .where(Stage.department_id == department.id)
    )
    if shipment_id is not None:
        query = query.join(Container, StageEvent.container_id == Container.id).where(
            Container.shipment_id == shipment_id
        )
    events: dict[int, list[LoggedEvent]] = defaultdict(list)
    for container_id, stage_code, event_type, occurred_at in session.execute(query):
        events[container_id].append(LoggedEvent(stage_code, event_type, occurred_at))

    containers = {
        c.id: c
        for c in session.scalars(
            select(Container)
            .where(Container.id.in_(events))
            .options(selectinload(Container.shipment).selectinload(Shipment.declarations))
        )
    }
    lanes = {cid: container_lane(c) for cid, c in containers.items()}
    if lane is not None:
        events = {cid: evs for cid, evs in events.items() if lanes[cid] is lane}

    current = open_visits(events, set(by_code))
    counts = stage_counts(
        list(by_code),
        (e for evs in events.values() for e in evs),
        current,
        day_start,
        day_end,
    )

    def over_target(stage: Stage, dwell: timedelta) -> bool | None:
        if stage.target_hours is None:
            return None
        return dwell > timedelta(hours=stage.target_hours)

    rows = []
    for item in current[:limit]:
        container = containers[item.container_id]
        stage = by_code[item.visit.stage_code]
        dwell = item.dwell(now)
        rows.append(
            BoardContainerOut(
                container_number=container.number,
                shipment_id=container.shipment_id,
                lane=lanes[item.container_id],
                stage_code=stage.code,
                entered_at=item.visit.entered_at,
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
                stage_code=c.stage_code,
                stage_name=by_code[c.stage_code].name,
                stage_name_ar=by_code[c.stage_code].name_ar,
                target_hours=by_code[c.stage_code].target_hours,
                in_stage_now=c.in_stage_now,
                entered_on_day=c.entered_on_day,
                left_on_day=c.left_on_day,
            )
            for c in counts
        ],
        total_containers=len(current),
        containers=rows,
    )
