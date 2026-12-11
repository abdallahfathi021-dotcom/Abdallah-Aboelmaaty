from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import SessionDep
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
def update_stage_target(code: str, body: StageTargetUpdate, session: SessionDep) -> Stage:
    """Set or clear the target time for one stage at this port.

    Targets start empty. Set them once there are real dwell measurements, so
    the delay alerts flag what is actually slow rather than a guess.
    """
    query = select(Stage).where(Stage.code == code).options(selectinload(Stage.department))
    stage = session.scalar(query)
    if stage is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "stage not found")
    stage.target_hours = body.target_hours
    session.commit()
    return stage
