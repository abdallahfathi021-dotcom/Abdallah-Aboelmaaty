from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, SessionDep
from app.models import Alert, AlertKind, Department, User, UserRole
from app.schemas import AlertOut, AlertSummaryOut

router = APIRouter(tags=["alerts"])


class AlertStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    ALL = "all"


def _visible_department_id(session: SessionDep, user: User, department: str | None) -> int | None:
    """The department whose alerts to show, or None for all of them.

    A department user only ever gets their own.
    """
    if user.role is UserRole.DEPARTMENT:
        if department is not None and department != user.department_code:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "you can only see your own department's alerts"
            )
        return user.department_id
    if user.role not in (UserRole.SUPERVISOR, UserRole.ADMIN):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "alerts are for departments, supervisors and admins"
        )
    if department is None:
        return None
    department_id = session.scalar(select(Department.id).where(Department.code == department))
    if department_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "department not found")
    return department_id


@router.get("/alerts/summary", response_model=AlertSummaryOut)
def alert_summary(
    session: SessionDep,
    user: CurrentUser,
    department: Annotated[str | None, Query(description="Department code")] = None,
) -> AlertSummaryOut:
    """How many alerts are open now, in total and per kind. Same access as ``/alerts``."""
    query = select(Alert.kind, func.count()).where(Alert.closed_at.is_(None)).group_by(Alert.kind)
    department_id = _visible_department_id(session, user, department)
    if department_id is not None:
        query = query.where(Alert.department_id == department_id)
    counts = {kind: count for kind, count in session.execute(query)}
    return AlertSummaryOut(
        open=sum(counts.values()),
        stage_over_target=counts.get(AlertKind.STAGE_OVER_TARGET, 0),
        free_storage_ending=counts.get(AlertKind.FREE_STORAGE_ENDING, 0),
    )


@router.get("/alerts", response_model=list[AlertOut])
def list_alerts(
    session: SessionDep,
    user: CurrentUser,
    department: Annotated[str | None, Query(description="Department code")] = None,
    status_: Annotated[AlertStatus, Query(alias="status")] = AlertStatus.OPEN,
    kind: AlertKind | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[AlertOut]:
    """Delay alerts raised by the periodic check, oldest first.

    Open alerts are what a department should act on now. Closed alerts are
    kept as history. Supervisors and admins see every department's alerts;
    a department user sees only their own department's.
    """
    department_id = _visible_department_id(session, user, department)
    query = select(Alert).options(
        selectinload(Alert.container), selectinload(Alert.stage), selectinload(Alert.department)
    )
    if department_id is not None:
        query = query.where(Alert.department_id == department_id)
    if status_ is AlertStatus.OPEN:
        query = query.where(Alert.closed_at.is_(None))
    elif status_ is AlertStatus.CLOSED:
        query = query.where(Alert.closed_at.is_not(None))
    if kind is not None:
        query = query.where(Alert.kind == kind)
    query = query.order_by(Alert.opened_at, Alert.id).limit(limit).offset(offset)

    return [
        AlertOut(
            id=a.id,
            kind=a.kind,
            status="open" if a.closed_at is None else "closed",
            container_number=a.container.number,
            stage_code=a.stage.code,
            department_code=a.department.code,
            visit_entered_at=a.visit_entered_at,
            due_at=a.due_at,
            opened_at=a.opened_at,
            closed_at=a.closed_at,
            close_reason=a.close_reason,
            target_minutes=a.target_minutes,
        )
        for a in session.scalars(query)
    ]
