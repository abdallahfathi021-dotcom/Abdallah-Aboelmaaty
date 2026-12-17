"""Holds: reasons a container may not be released yet.

The only hold today is an X-ray suspicion. It opens when the X-ray unit
records a scan exit endorsed "suspicion", with its report and suspicion
memo, and is handed over to the movement officer. It closes when the movement
officer and the case committee sign, after the container has been brought
back to physical inspection and opened in the yard.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EventType, Hold, HoldReason, Stage, StageEvent, User
from app.transitions import INSPECTION_STAGE


class HoldError(ValueError):
    """The hold cannot be changed this way."""


def has_open_hold(session: Session, container_id: int) -> bool:
    open_hold = select(Hold.id).where(Hold.container_id == container_id, Hold.closed_at.is_(None))
    return bool(session.scalar(select(open_hold.exists())))


def open_suspicion_hold(
    session: Session,
    event: StageEvent,
    *,
    report_number: str,
    memo_number: str,
    user: User | None,
) -> Hold:
    """Open the hold raised by an X-ray exit endorsed "suspicion"."""
    hold = Hold(
        container_id=event.container_id,
        reason=HoldReason.XRAY_SUSPICION,
        report_number=report_number,
        memo_number=memo_number,
        raised_by_event=event,
        raised_at=event.occurred_at,
        raised_department_id=event.stage.department_id,
        raised_by=user,
    )
    session.add(hold)
    return hold


def close_hold(
    session: Session,
    hold: Hold,
    *,
    closed_at: datetime,
    movement_officer: str,
    committee_members: list[str],
    notes: str | None,
    user: User,
    now: datetime,
) -> None:
    """Close ``hold`` with the movement officer's and committee's signatures.

    The container must have been brought back to physical inspection (opened
    in the yard) after the hold was raised, and no later than ``closed_at``.
    """
    if not hold.is_open:
        raise HoldError("hold is already closed")
    if closed_at > now:
        raise HoldError("closing time is in the future")
    if closed_at < hold.raised_at:
        raise HoldError("closing time is earlier than when the hold was raised")
    reopened = session.scalar(
        select(StageEvent.id)
        .join(Stage, StageEvent.stage_id == Stage.id)
        .where(
            StageEvent.container_id == hold.container_id,
            Stage.code == INSPECTION_STAGE,
            StageEvent.event_type == EventType.ENTER,
            StageEvent.occurred_at >= hold.raised_at,
            StageEvent.occurred_at <= closed_at,
        )
        .limit(1)
    )
    if reopened is None:
        raise HoldError(
            "the container has to be brought back to physical inspection "
            "and opened before the hold is closed"
        )
    hold.closed_at = closed_at
    hold.movement_officer = movement_officer
    hold.committee_members = committee_members
    hold.close_notes = notes
    hold.closed_by = user
