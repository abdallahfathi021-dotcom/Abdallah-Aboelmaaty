from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import AdminUser, SessionDep
from app.audit import diff, record_change
from app.models import Department, Stage
from app.schemas import (
    DepartmentContactsOut,
    DepartmentContactsUpdate,
    DepartmentOut,
    StageOut,
    StageTargetUpdate,
)

router = APIRouter(tags=["reference"])


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(session: SessionDep) -> list[Department]:
    return list(session.scalars(select(Department).order_by(Department.id)))


def _department_or_404(session: SessionDep, code: str) -> Department:
    department = session.scalar(select(Department).where(Department.code == code))
    if department is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "department not found")
    return department


@router.get("/departments/{code}/contacts", response_model=DepartmentContactsOut)
def get_department_contacts(code: str, session: SessionDep, user: AdminUser) -> Department:
    """Where this department's delay alerts are emailed. Admins only."""
    return _department_or_404(session, code)


@router.patch("/departments/{code}/contacts", response_model=DepartmentContactsOut)
def update_department_contacts(
    code: str, body: DepartmentContactsUpdate, session: SessionDep, user: AdminUser
) -> Department:
    """Set or clear the department's alert mailbox and its supervisor's address.

    Use a shared mailbox rather than one person's address where there is one.
    Admins only; every change is written to the audit log.
    """
    department = _department_or_404(session, code)
    new = body.model_dump(include=body.model_fields_set)
    old = {field: getattr(department, field) for field in new}
    for field, value in new.items():
        setattr(department, field, value)
    record_change(
        session,
        actor=user,
        action="update",
        entity_type="department",
        entity_key=department.code,
        changes=diff(old, new),
    )
    session.commit()
    return department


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
    old = stage.target_minutes
    stage.target_minutes = body.target_minutes
    if old != body.target_minutes:
        record_change(
            session,
            actor=user,
            action="update",
            entity_type="stage",
            entity_key=stage.code,
            changes={"target_minutes": {"old": old, "new": body.target_minutes}},
        )
    session.commit()
    return stage
