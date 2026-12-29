from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app import container_number
from app.agency_reviews import container_reviews, release_blocker
from app.api.deps import RecorderUser, SessionDep
from app.dwell import StageVisit, build_timeline
from app.holds import has_open_hold, open_suspicion_hold
from app.lanes import container_lane
from app.models import Container, EventType, Hold, Shipment, Stage, StageEvent, UserRole
from app.route import came_from, expected_next
from app.schemas import (
    AgencyReviewOut,
    ContainerCreate,
    ContainerOut,
    HoldOut,
    RouteStageOut,
    StageEventCreate,
    StageEventOut,
    StageTotalOut,
    StageVisitOut,
    TimelineOut,
)
from app.transitions import (
    INSPECTION_STAGE,
    XRAY_QUEUE_STAGE,
    LoggedEvent,
    TransitionError,
    ends_xray_queue,
    pending_return_inspection,
    return_after_xray,
    validate_event,
    xray_endorsement,
)

router = APIRouter(tags=["containers"])


def get_container_or_404(session: SessionDep, number: str) -> Container:
    number = container_number.normalize(number)
    container = session.scalar(select(Container).where(Container.number == number))
    if container is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "container not found")
    return container


@router.post("/containers", response_model=ContainerOut, status_code=status.HTTP_201_CREATED)
def create_container(body: ContainerCreate, session: SessionDep, user: RecorderUser) -> Container:
    if body.shipment_id is not None and session.get(Shipment, body.shipment_id) is None:
        raise HTTPException(422, "shipment does not exist")
    container = Container(**body.model_dump())
    session.add(container)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "container already registered") from None
    return container


@router.get("/containers", response_model=list[ContainerOut])
def list_containers(
    session: SessionDep,
    q: str | None = Query(
        default=None,
        description="Part of a container number, 3 to 11 letters or digits. "
        "Case, spaces and dashes are ignored.",
    ),
    shipment_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[Container]:
    """Containers in the order they were registered, or those matching ``q``.

    People often have only the last digits, so numbers that end with ``q``
    come first, then the other matches, each in number order.
    """
    query = select(Container).limit(limit).offset(offset)
    if q is None:
        query = query.order_by(Container.id)
    else:
        if not container_number.is_searchable(q):
            raise HTTPException(
                422,
                f"q must be {container_number.MIN_SEARCH_LENGTH} to 11 letters or digits "
                "of a container number",
            )
        part = container_number.normalize(q)
        query = query.where(Container.number.contains(part, autoescape=True)).order_by(
            Container.number.endswith(part, autoescape=True).desc(), Container.number
        )
    if shipment_id is not None:
        query = query.where(Container.shipment_id == shipment_id)
    return list(session.scalars(query))


@router.get("/containers/{number}", response_model=ContainerOut)
def get_container(number: str, session: SessionDep) -> Container:
    return get_container_or_404(session, number)


@router.post(
    "/containers/{number}/events",
    response_model=StageEventOut,
    status_code=status.HTTP_201_CREATED,
)
def record_stage_event(
    number: str, body: StageEventCreate, session: SessionDep, user: RecorderUser
) -> StageEvent:
    """Record a container entering or leaving a stage.

    A department user may only record events for the stages their own
    department owns. Admins may record any stage, to correct mistakes.

    Entering ``xray_scan`` means the scan starts. If the container is still in
    ``xray_queue``, its exit from the queue is recorded at the same time.
    """
    container = get_container_or_404(session, number)
    # Serialize writers for the same container so two departments recording
    # at once cannot both pass the checks below.
    session.execute(select(Container.id).where(Container.id == container.id).with_for_update())

    stage = session.scalar(select(Stage).where(Stage.code == body.stage_code))
    if stage is None:
        raise HTTPException(422, f"unknown stage '{body.stage_code}'")
    if user.role is UserRole.DEPARTMENT and stage.department_id != user.department_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"stage '{stage.code}' belongs to another department; "
            f"you can record events for {user.department_code} only",
        )

    history = [
        LoggedEvent(e.stage.code, e.event_type, e.occurred_at, e.outcome) for e in container.events
    ]
    new = LoggedEvent(stage.code, body.event_type, body.occurred_at, body.outcome)
    try:
        validate_event(
            history,
            new,
            red_lane_only=stage.red_lane_only,
            lane=container_lane(container),
            now=datetime.now(UTC),
            has_open_hold=has_open_hold(session, container.id),
            agency_blocker=release_blocker(container_reviews(session, container.id)),
        )
    except TransitionError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None

    if ends_xray_queue(history, new):
        queue = session.scalar(select(Stage).where(Stage.code == XRAY_QUEUE_STAGE))
        session.add(
            StageEvent(
                container_id=container.id,
                stage=queue,
                event_type=EventType.EXIT,
                occurred_at=body.occurred_at,
                recorded_by=user,
            )
        )
        session.flush()  # numbered before the scan, so the log reads in order

    event = StageEvent(
        container_id=container.id,
        stage=stage,
        event_type=body.event_type,
        occurred_at=body.occurred_at,
        outcome=body.outcome,
        notes=body.notes,
        recorded_by=user,
    )
    session.add(event)
    if body.report_number is not None and body.memo_number is not None:
        # Suspicion: the X-ray unit raises the hold and hands it to the
        # movement officer in the same step.
        open_suspicion_hold(
            session,
            event,
            report_number=body.report_number,
            memo_number=body.memo_number,
            user=user,
        )
    session.commit()
    session.refresh(event)
    return event


def _container_events(session: SessionDep, container: Container) -> list[StageEvent]:
    """The container's event log in order, with each event's stage and author."""
    query = (
        select(StageEvent)
        .where(StageEvent.container_id == container.id)
        .options(
            selectinload(StageEvent.stage).selectinload(Stage.department),
            selectinload(StageEvent.recorded_by),
        )
        .order_by(StageEvent.occurred_at, StageEvent.id)
    )
    return list(session.scalars(query))


@router.get("/containers/{number}/events", response_model=list[StageEventOut])
def list_stage_events(number: str, session: SessionDep) -> list[StageEvent]:
    return _container_events(session, get_container_or_404(session, number))


@router.get("/containers/{number}/timeline", response_model=TimelineOut)
def get_timeline(number: str, session: SessionDep) -> TimelineOut:
    """Where the container is now, and how long it spent in each stage."""
    container = get_container_or_404(session, number)
    stages = {
        s.code: s for s in session.scalars(select(Stage).options(selectinload(Stage.department)))
    }
    events = [
        LoggedEvent(e.stage.code, e.event_type, e.occurred_at, e.outcome, e.recorded_by_username)
        for e in _container_events(session, container)
    ]
    timeline = build_timeline(events, now=datetime.now(UTC))
    endorsements = [x for x in map(xray_endorsement, events) if x is not None]
    holds = session.scalars(
        select(Hold)
        .where(Hold.container_id == container.id)
        .options(
            selectinload(Hold.container),
            selectinload(Hold.raised_department),
            selectinload(Hold.raised_by),
            selectinload(Hold.closed_by),
        )
        .order_by(Hold.raised_at, Hold.id)
    )
    end = timeline.completed_at or timeline.now

    def visit_out(visit: StageVisit) -> StageVisitOut:
        stage = stages[visit.stage_code]
        return StageVisitOut(
            stage_code=stage.code,
            stage_name=stage.name,
            department_code=stage.department.code,
            entered_at=visit.entered_at,
            exited_at=visit.exited_at,
            is_open=visit.is_open,
            dwell_seconds=int(visit.dwell(end).total_seconds()),
            outcome=visit.outcome,
            entered_by=visit.entered_by,
            exited_by=visit.exited_by,
            after_xray=(
                return_after_xray(events, visit.entered_at)
                if visit.stage_code == INSPECTION_STAGE
                else None
            ),
        )

    # Seen from the stage entered last, or left last when it is between stages.
    before = after = None
    if timeline.visits and timeline.completed_at is None:
        if timeline.current:
            latest = timeline.current[-1]
            previous = came_from(timeline.visits, latest)
        else:
            latest = previous = max(timeline.visits, key=lambda v: (v.exited_at, v.entered_at))
        before = stages[previous.stage_code] if previous else None
        next_code = expected_next(
            events, timeline.visits, stages.values(), container_lane(container), latest.stage_code
        )
        after = stages[next_code] if next_code else None

    totals = sorted(timeline.stage_totals.items(), key=lambda item: stages[item[0]].sequence)
    return TimelineOut(
        container_number=container.number,
        lane=container_lane(container),
        started_at=timeline.started_at,
        completed_at=timeline.completed_at,
        elapsed_seconds=int(timeline.elapsed.total_seconds()),
        waiting_seconds=int(timeline.waiting.total_seconds()),
        current=[visit_out(v) for v in timeline.current],
        came_from=RouteStageOut.model_validate(before) if before else None,
        expected_next=RouteStageOut.model_validate(after) if after else None,
        visits=[visit_out(v) for v in timeline.visits],
        stage_totals=[
            StageTotalOut(
                stage_code=code,
                stage_name=stages[code].name,
                total_seconds=int(total.total_seconds()),
            )
            for code, total in totals
        ],
        xray_endorsement=endorsements[-1] if endorsements else None,
        return_inspection_pending=pending_return_inspection(events),
        holds=[HoldOut.model_validate(h) for h in holds],
        agency_reviews=[
            AgencyReviewOut.model_validate(r) for r in container_reviews(session, container.id)
        ],
        as_of=timeline.now,
    )
