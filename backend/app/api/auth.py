from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.deps import CurrentUser, SessionDep
from app.auth import authenticate, issue_token
from app.config import get_settings
from app.models import User
from app.schemas import LoginOut, LoginRequest, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginOut)
def login(body: LoginRequest, session: SessionDep) -> LoginOut:
    """Exchange a username and password for a bearer token.

    Send the token on later requests as ``Authorization: Bearer <token>``.
    """
    user = authenticate(session, body.username, body.password)
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "wrong username or password, or the account is disabled",
        )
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
