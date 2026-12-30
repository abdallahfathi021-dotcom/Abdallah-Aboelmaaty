"""Creating and changing user accounts, shared by the API and the command line.

Every change is written to the audit log. Passwords never are: the log only
says that the password was changed.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import diff, record_change
from app.auth import MIN_PASSWORD_LENGTH, hash_password, revoke_user_tokens
from app.login_limits import forget_failures
from app.models import Department, User, UserRole


class UserError(ValueError):
    """A user account change that cannot be made, with a message for the caller."""


class UsernameTaken(UserError):
    pass


def _department(session: Session, role: UserRole, code: str | None) -> Department | None:
    if role is UserRole.DEPARTMENT:
        if code is None:
            raise UserError("a department user needs a department")
        department = session.scalar(select(Department).where(Department.code == code))
        if department is None:
            raise UserError(f"unknown department '{code}'")
        return department
    if code is not None:
        raise UserError("only department users belong to a department")
    return None


def _check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise UserError(f"the password needs at least {MIN_PASSWORD_LENGTH} characters")


def _snapshot(user: User) -> dict[str, Any]:
    return {
        "full_name": user.full_name,
        "role": user.role.value,
        "department": user.department.code if user.department else None,
        "is_active": user.is_active,
    }


def create_user(
    session: Session,
    *,
    username: str,
    password: str,
    role: UserRole,
    department_code: str | None = None,
    full_name: str | None = None,
    actor: User | None,
) -> User:
    if session.scalar(select(User.id).where(User.username == username)) is not None:
        raise UsernameTaken(f"username '{username}' is taken")
    _check_password(password)
    user = User(
        username=username,
        full_name=full_name,
        password_hash=hash_password(password),
        role=role,
        department=_department(session, role, department_code),
        is_active=True,
    )
    session.add(user)
    session.flush()
    record_change(
        session,
        actor=actor,
        action="create",
        entity_type="user",
        entity_key=username,
        changes=diff({}, _snapshot(user)),
    )
    return user


_UNSET: Any = object()


def update_user(
    session: Session,
    user: User,
    *,
    actor: User | None,
    full_name: str | None = _UNSET,
    role: UserRole = _UNSET,
    department_code: str | None = _UNSET,
    is_active: bool = _UNSET,
    password: str = _UNSET,
) -> User:
    """Change only the fields that are passed.

    Changing the role or the department, disabling the account or setting a
    new password signs the user out of every session.
    """
    before = _snapshot(user)
    if actor is not None and actor.id == user.id and (role is not _UNSET or is_active is False):
        raise UserError("you cannot change your own role or disable your own account")

    new_role = user.role if role is _UNSET else role
    if department_code is _UNSET:
        department_code = before["department"] if new_role is UserRole.DEPARTMENT else None
    user.department = _department(session, new_role, department_code)
    user.role = new_role
    if full_name is not _UNSET:
        user.full_name = full_name
    if is_active is not _UNSET:
        user.is_active = is_active

    changes = diff(before, _snapshot(user))
    if password is not _UNSET:
        _check_password(password)
        user.password_hash = hash_password(password)
        changes["password"] = {"old": None, "new": "changed"}
        # Whoever was locked out may use the new password right away.
        forget_failures(session, user.username)

    if changes.keys() & {"role", "department", "is_active", "password"}:
        revoke_user_tokens(session, user.id, datetime.now(UTC))
    session.flush()
    record_change(
        session,
        actor=actor,
        action="update",
        entity_type="user",
        entity_key=user.username,
        changes=changes,
    )
    return user
