"""Limits on repeated failed logins, so a password cannot be guessed by trying.

Failures are counted per username and per client address over the last
``LOGIN_LOCK_MINUTES``. At the limit, logins are refused, even with the right
password, until the oldest of those failures is that old. Refused attempts are
not counted, so trying during the wait does not make it longer.

A username that does not exist is counted in the same way, so that a lock does
not tell whether the account exists.
"""

import hashlib
import ipaddress
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import LoginFailure, User

# How long failures are kept for an admin to look at.
KEEP_FAILURES = timedelta(days=90)


@dataclass(frozen=True)
class LoginPolicy:
    max_per_username: int
    max_per_address: int  # 0 turns the limit per address off
    window: timedelta

    @classmethod
    def from_settings(cls, settings: Settings) -> "LoginPolicy":
        return cls(
            max_per_username=settings.login_max_failures,
            max_per_address=settings.login_max_failures_per_address,
            window=timedelta(minutes=settings.login_lock_minutes),
        )


def username_key(username: str) -> str:
    return hashlib.sha256(username.encode()).hexdigest()


def address_key(host: str | None) -> str | None:
    """The address failures are counted under.

    An IPv6 client usually has a whole /64 network to pick addresses from, so
    that network counts as one client.
    """
    if host is None:
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host[:50]
    if isinstance(address, ipaddress.IPv4Address):
        return str(address)
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network((int(address), 64), strict=False))


def hold_username(session: Session, username: str) -> None:
    """Let one login at a time through per username, until the transaction ends.

    Otherwise many guesses sent at the same moment would all be checked before
    the first failure is counted.
    """
    key = int.from_bytes(bytes.fromhex(username_key(username))[:8], signed=True)
    session.execute(select(func.pg_advisory_xact_lock(key)))


def _locked_until(
    session: Session, matches: ColumnElement[bool], limit: int, now: datetime, window: timedelta
) -> datetime | None:
    nth_newest = session.scalar(
        select(LoginFailure.occurred_at)
        .where(matches, LoginFailure.occurred_at > now - window)
        .order_by(LoginFailure.occurred_at.desc())
        .offset(limit - 1)
        .limit(1)
    )
    return None if nth_newest is None else nth_newest + window


def locked_until(
    session: Session, username: str, address: str | None, now: datetime, policy: LoginPolicy
) -> datetime | None:
    """When this username and address may try again, or None if they may now."""
    ends = [
        _locked_until(
            session,
            LoginFailure.username_key == username_key(username),
            policy.max_per_username,
            now,
            policy.window,
        )
    ]
    if policy.max_per_address and address is not None:
        ends.append(
            _locked_until(
                session,
                LoginFailure.client_address == address,
                policy.max_per_address,
                now,
                policy.window,
            )
        )
    return max((end for end in ends if end is not None), default=None)


def record_failure(
    session: Session, username: str, address: str | None, now: datetime, policy: LoginPolicy
) -> None:
    session.execute(delete(LoginFailure).where(LoginFailure.occurred_at < now - KEEP_FAILURES))
    # The key of an unknown username is of no use after the window, and people
    # do type a password in the username field by mistake.
    session.execute(
        update(LoginFailure)
        .where(
            LoginFailure.user_id.is_(None),
            LoginFailure.username_key.is_not(None),
            LoginFailure.occurred_at < now - policy.window,
        )
        .values(username_key=None)
    )
    session.add(
        LoginFailure(
            occurred_at=now,
            username_key=username_key(username),
            user_id=session.scalar(select(User.id).where(User.username == username)),
            client_address=address,
        )
    )


def forget_failures(session: Session, username: str) -> None:
    """Start the username's count again, after a login or a new password.

    The failures stay in the log, and still count for the address: signing in
    to one account must not allow more guesses at others.
    """
    session.execute(
        update(LoginFailure)
        .where(LoginFailure.username_key == username_key(username))
        .values(username_key=None)
    )
