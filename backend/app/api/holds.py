from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.containers import get_container_or_404
from app.api.deps import HoldCloser, SessionDep
from app.holds import HoldError, close_hold
from app.models import Hold
from app.schemas import HoldClose, HoldOut

router = APIRouter(tags=["holds"])

_LOAD = (
    selectinload(Hold.container),
    selectinload(Hold.raised_department),
    selectinload(Hold.raised_by),
    selectinload(Hold.closed_by),
)


@router.get("/holds", response_model=list[HoldOut])
def list_holds(
    session: SessionDep,
    status_: Literal["open", "closed", "all"] = Query(default="open", alias="status"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[Hold]:
    """Holds across all containers, oldest first. Open ones by default."""
    query = select(Hold).options(*_LOAD).order_by(Hold.raised_at, Hold.id)
    if status_ == "open":
        query = query.where(Hold.closed_at.is_(None))
    elif status_ == "closed":
        query = query.where(Hold.closed_at.is_not(None))
    return list(session.scalars(query.limit(limit).offset(offset)))


@router.get("/containers/{number}/holds", response_model=list[HoldOut])
def container_holds(number: str, session: SessionDep) -> list[Hold]:
    """Every hold of a container, open or closed, oldest first."""
    container = get_container_or_404(session, number)
    query = (
        select(Hold)
        .where(Hold.container_id == container.id)
        .options(*_LOAD)
        .order_by(Hold.raised_at, Hold.id)
    )
    return list(session.scalars(query))


@router.post("/holds/{hold_id}/close", response_model=HoldOut)
def close(hold_id: int, body: HoldClose, session: SessionDep, user: HoldCloser) -> Hold:
    """Lift a hold with the movement officer's and the committee's signatures.

    The container must have been brought back to physical inspection after
    the hold was raised. Once closed, customs release may go ahead.
    """
    hold = session.scalar(select(Hold).where(Hold.id == hold_id).with_for_update())
    if hold is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "hold not found")
    try:
        close_hold(
            session,
            hold,
            closed_at=body.closed_at,
            movement_officer=body.movement_officer,
            committee_members=body.committee_members,
            notes=body.notes,
            user=user,
            now=datetime.now(UTC),
        )
    except HoldError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    session.commit()
    session.refresh(hold)
    return hold
