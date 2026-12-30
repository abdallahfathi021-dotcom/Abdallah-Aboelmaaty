from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import AdminUser, SessionDep
from app.models import AuditEntry, LoginFailure, User
from app.schemas import AuditEntryOut, LoginFailureOut, UserCreate, UserOut, UserUpdate
from app.users import UserError, UsernameTaken, create_user, update_user

router = APIRouter(tags=["users"])


@router.get("/users", response_model=list[UserOut])
def list_users(session: SessionDep, admin: AdminUser) -> list[User]:
    query = select(User).options(selectinload(User.department)).order_by(User.username)
    return list(session.scalars(query))


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def add_user(body: UserCreate, session: SessionDep, admin: AdminUser) -> User:
    """Create an account. A department user needs ``department_code``; others must not have one."""
    try:
        user = create_user(
            session,
            username=body.username,
            password=body.password,
            role=body.role,
            department_code=body.department_code,
            full_name=body.full_name,
            actor=admin,
        )
    except UsernameTaken as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except UserError as error:
        raise HTTPException(422, str(error)) from None
    session.commit()
    return user


@router.patch("/users/{username}", response_model=UserOut)
def change_user(username: str, body: UserUpdate, session: SessionDep, admin: AdminUser) -> User:
    """Change a user's name, role, department, password, or disable the account.

    Users are disabled rather than deleted, so the events they recorded keep
    their author. A change of role, department or password, or disabling,
    signs the user out everywhere.
    """
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "user not found")
    fields = body.model_dump(include=body.model_fields_set)
    for name in ("role", "is_active", "password"):
        if name in fields and fields[name] is None:
            raise HTTPException(422, f"{name} cannot be empty")
    try:
        update_user(session, user, actor=admin, **fields)
    except UserError as error:
        raise HTTPException(422, str(error)) from None
    session.commit()
    return user


@router.get("/audit-log", response_model=list[AuditEntryOut])
def audit_log(
    session: SessionDep,
    admin: AdminUser,
    entity_type: str | None = Query(default=None, description="stage or user"),
    entity_key: str | None = Query(default=None, description="stage code or username"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[AuditEntry]:
    """Changes to reference data, newest first."""
    query = select(AuditEntry).options(selectinload(AuditEntry.user))
    if entity_type is not None:
        query = query.where(AuditEntry.entity_type == entity_type)
    if entity_key is not None:
        query = query.where(AuditEntry.entity_key == entity_key)
    query = query.order_by(AuditEntry.created_at.desc(), AuditEntry.id.desc())
    return list(session.scalars(query.limit(limit).offset(offset)))


@router.get("/login-failures", response_model=list[LoginFailureOut])
def login_failures(
    session: SessionDep,
    admin: AdminUser,
    username: str | None = Query(default=None),
    client_address: str | None = Query(default=None, description="as listed in the results"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[LoginFailure]:
    """Failed logins of the last 90 days, newest first.

    Attempts refused with 429 are not listed: their password was not checked.
    """
    query = select(LoginFailure).options(selectinload(LoginFailure.user))
    if username is not None:
        query = query.join(LoginFailure.user).where(User.username == username)
    if client_address is not None:
        query = query.where(LoginFailure.client_address == client_address)
    query = query.order_by(LoginFailure.occurred_at.desc(), LoginFailure.id.desc())
    return list(session.scalars(query.limit(limit).offset(offset)))
