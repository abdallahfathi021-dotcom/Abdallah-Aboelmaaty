from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth import user_for_token
from app.db import get_session
from app.models import User, UserRole

SessionDep = Annotated[Session, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False, description="Token from POST /auth/login")


def get_current_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    """The signed-in user, from the ``Authorization: Bearer <token>`` header."""
    found = None
    if credentials is not None:
        found = user_for_token(session, credentials.credentials, datetime.now(UTC))
    if found is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "not signed in, or the login has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user, token = found
    request.state.access_token = token
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: UserRole) -> Callable[[User], User]:
    """Dependency that lets only users with one of ``roles`` through."""

    def check(user: CurrentUser) -> User:
        if user.role not in roles:
            allowed = ", ".join(r.value for r in roles)
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"needs one of these roles: {allowed}")
        return user

    return check


# Department users register shipments, containers and declarations, and
# record stage events; admins may too, to correct mistakes.
RecorderUser = Annotated[User, Depends(require_role(UserRole.DEPARTMENT, UserRole.ADMIN))]
AdminUser = Annotated[User, Depends(require_role(UserRole.ADMIN))]
SupervisorUser = Annotated[User, Depends(require_role(UserRole.SUPERVISOR, UserRole.ADMIN))]


# Lifting a hold is recorded by the inspection unit (the container is opened
# in its yard), or by a supervisor or admin.
HOLD_CLOSER_DEPARTMENTS = frozenset({"customs_inspection"})


def require_hold_closer(user: CurrentUser) -> User:
    if user.role in (UserRole.SUPERVISOR, UserRole.ADMIN):
        return user
    if user.department_code in HOLD_CLOSER_DEPARTMENTS:
        return user
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        "a hold is closed by the inspection unit, a supervisor or an admin",
    )


HoldCloser = Annotated[User, Depends(require_hold_closer)]


AGENCY_DEPARTMENT = "regulatory_agencies"


def require_agency_recorder(user: CurrentUser) -> User:
    """The agencies share one department, which records for all of them."""
    if user.role is UserRole.ADMIN or user.department_code == AGENCY_DEPARTMENT:
        return user
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        "agency samples and decisions are recorded by the regulatory agencies, or by an admin",
    )


AgencyRecorder = Annotated[User, Depends(require_agency_recorder)]
