from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import AdminUser, SessionDep
from app.audit import record_change
from app.models import Department, Stage
from app.schemas import DepartmentOut, StageOut, StageTargetUpdate

router = APIRouter(tags=["reference"])


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(session: SessionDep) -> list[Department]:
    return list(session.scalars(select(Department).order_by(Department.id)))


@router.get("/stages", response_model=list[StageOut])
def list_stages(session: SessionDep) -> list[Stage]:
    query = select(Stage).options(selectinload(Stage.department)).order_by(Stage.sequence)
    return list(session.scalars(query))


@router.patch("/stages/{code}", response_model=StageOut)
def update_stage_target(
    code: str, body: StageTargetUpdate, session: SessionDep, user: AdminUser
) -> Stage:
    """Set or clear the target time for one stage at this port.

    Targets start empty. Set them once there are real dwell measurements, so
    the delay alerts flag what is actually slow rather than a guess. Admins
    only; every change is written to the audit log.
    """
    query = select(Stage).where(Stage.code == code).options(selectinload(Stage.department))
    stage = session.scalar(query)
    if stage is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "stage not found")
    old = stage.target_hours
    stage.target_hours = body.target_hours
    if old != body.target_hours:
        record_change(
            session,
            actor=user,
            action="update",
            entity_type="stage",
            entity_key=stage.code,
            changes={"target_hours": {"old": old, "new": body.target_hours}},
        )
    session.commit()
    return stage
