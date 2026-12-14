"""Test setup.

Tests run against a real PostgreSQL database (``TEST_DATABASE_URL``). The
schema is built by running the Alembic migrations, so the migrations are
tested too. Each test runs inside a transaction that is rolled back.
"""

import os
from pathlib import Path

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://tracking:tracking@localhost:5432/tracking_test",
)
# Must be set before the app (and its engine) is imported.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import itertools  # noqa: E402
from datetime import timedelta  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.auth import issue_token  # noqa: E402
from app.db import get_session  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import UserRole  # noqa: E402
from app.users import create_user  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _alembic_config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    return config


@pytest.fixture(scope="session")
def engine():
    config = _alembic_config()
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    engine = create_engine(TEST_DATABASE_URL)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine):
    connection = engine.connect()
    transaction = connection.begin()
    # Commits inside the code under test become savepoints, so the outer
    # transaction can still roll everything back.
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    transaction.rollback()
    connection.close()


# Synthetic test password; never used outside the test database.
TEST_PASSWORD = "test-password-123"
_usernames = itertools.count(1)


@pytest.fixture
def make_user(session):
    """Create a user and return ``(user, headers)`` that sign requests in as them."""

    def make(role: UserRole | str = UserRole.ADMIN, department: str | None = None, **extra):
        user = create_user(
            session,
            username=extra.pop("username", f"test-user-{next(_usernames)}"),
            password=TEST_PASSWORD,
            role=UserRole(role),
            department_code=department,
            actor=None,
            **extra,
        )
        token, _ = issue_token(session, user, timedelta(hours=1))
        session.commit()
        return user, {"Authorization": f"Bearer {token}"}

    return make


@pytest.fixture
def new_client(session):
    """Make test clients that share the test's database session."""
    clients = []

    def make(headers: dict | None = None) -> TestClient:
        app = create_app()
        app.dependency_overrides[get_session] = lambda: session
        client = TestClient(app, headers=headers)
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def anon_client(new_client):
    """A client that is not signed in."""
    return new_client()


@pytest.fixture
def client(new_client, make_user):
    """A client signed in as an admin, who may record events for any stage."""
    _, headers = make_user(UserRole.ADMIN)
    return new_client(headers)


@pytest.fixture
def as_user(new_client, make_user):
    """A client signed in as a new user: ``as_user("department", "customs_xray")``."""

    def make(role: UserRole | str, department: str | None = None) -> TestClient:
        _, headers = make_user(role, department)
        return new_client(headers)

    return make
