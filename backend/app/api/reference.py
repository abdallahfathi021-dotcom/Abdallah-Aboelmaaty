from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import SessionDep
from app.models import Department, Stage
from app.schemas import DepartmentOut, StageOut

router = APIRouter(tags=["reference"])


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(session: SessionDep) -> list[Department]:
    return list(session.scalars(select(Department).order_by(Department.id)))


@router.get("/stages", response_model=list[StageOut])
def list_stages(session: SessionDep) -> list[Stage]:
    query = select(Stage).options(selectinload(Stage.department)).order_by(Stage.sequence)
    return list(session.scalars(query))
