import math
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.deps import CurrentUser, SessionDep
from app.auth import authenticate, issue_token
from app.config import get_settings
from app.login_limits import (
    LoginPolicy,
    address_key,
    forget_failures,
    hold_username,
    locked_until,
    record_failure,
)
from app.models import User
from app.schemas import LoginOut, LoginRequest, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/login",
    response_model=LoginOut,
    responses={
        401: {"description": "Wrong username or password, or the account is disabled"},
        429: {"description": "Too many failed logins"},
    },
)
def login(body: LoginRequest, request: Request, session: SessionDep) -> LoginOut:
    """Exchange a username and password for a bearer token.

    Send the token on later requests as ``Authorization: Bearer <token>``.
    After too many failed logins the answer is 429, with the seconds to wait in
    ``Retry-After``.
    """
    policy = LoginPolicy.from_settings(get_settings())
    address = address_key(request.client.host if request.client else None)
    hold_username(session, body.username)
    now = datetime.now(UTC)
    locked = locked_until(session, body.username, address, now, policy)
    if locked is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many failed logins, try again later",
            headers={"Retry-After": str(math.ceil((locked - now).total_seconds()))},
        )
    user = authenticate(session, body.username, body.password)
    if user is None:
        record_failure(session, body.username, address, now, policy)
        session.commit()
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "wrong username or password, or the account is disabled",
        )
    forget_failures(session, body.username)
    lifetime = timedelta(hours=get_settings().access_token_hours)
    token, row = issue_token(session, user, lifetime)
    session.commit()
    return LoginOut(
        access_token=token, expires_at=row.expires_at, user=UserOut.model_validate(user)
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, user: CurrentUser, session: SessionDep) -> Response:
    """Revoke the token used for this request."""
    request.state.access_token.revoked_at = datetime.now(UTC)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user
