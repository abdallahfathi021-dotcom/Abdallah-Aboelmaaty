"""Passwords and login tokens.

Passwords are hashed with scrypt from the standard library, with a random
salt per user. Login tokens are random strings handed to the client once;
only their SHA-256 hash is stored, so they can be looked up and revoked but
not read back from the database.
"""

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.models import AccessToken, User

# scrypt cost parameters: about 16 MiB of memory per hash.
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_LENGTH = 32

MIN_PASSWORD_LENGTH = 10

# How long a token's row is kept after the token stopped working, so that a
# recent login can still be looked into.
KEEP_ENDED_TOKENS = timedelta(days=30)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=n, r=r, p=p, dklen=_SCRYPT_LENGTH, maxmem=64 * 1024 * 1024
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def hash_password(password: str) -> str:
    """Return ``scrypt$n$r$p$salt$hash``, ready to store."""
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    actual = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, base64.b64decode(digest))


# Checked against when the username does not exist, so a failed login takes
# about as long whether or not the account exists.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def authenticate(session: Session, username: str, password: str) -> User | None:
    """The active user with this username and password, or None."""
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, user.password_hash) or not user.is_active:
        return None
    return user


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(session: Session, user: User, lifetime: timedelta) -> tuple[str, AccessToken]:
    """Create a login token. The plain token is returned once and never stored."""
    token = secrets.token_urlsafe(32)
    row = AccessToken(
        user_id=user.id,
        token_hash=token_hash(token),
        expires_at=datetime.now(UTC) + lifetime,
    )
    session.add(row)
    return token, row


def user_for_token(session: Session, token: str, now: datetime) -> tuple[User, AccessToken] | None:
    """The active user a valid, unexpired, unrevoked token belongs to."""
    row = session.scalar(select(AccessToken).where(AccessToken.token_hash == token_hash(token)))
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        return None
    if not row.user.is_active:
        return None
    return row.user, row


def revoke_user_tokens(session: Session, user_id: int, now: datetime) -> None:
    """Sign a user out everywhere, e.g. after a password change."""
    session.execute(
        update(AccessToken)
        .where(AccessToken.user_id == user_id, AccessToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def delete_ended_tokens(session: Session, now: datetime) -> int:
    """Delete the tokens that expired or were revoked long ago. Returns how many.

    Such a token is refused with or without its row, so nobody is signed out.
    """
    cutoff = now - KEEP_ENDED_TOKENS
    result = session.execute(
        delete(AccessToken).where(
            or_(AccessToken.expires_at < cutoff, AccessToken.revoked_at < cutoff)
        )
    )
    return result.rowcount
