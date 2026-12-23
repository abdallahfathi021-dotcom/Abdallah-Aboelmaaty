"""Migrations that change data, run against rows written before them.

Each test migrates inside a transaction that is rolled back, so the schema the
other tests use is left alone.
"""

import pytest
from alembic import command
from sqlalchemy import text

from tests.conftest import _alembic_config


@pytest.fixture
def migrate(engine):
    """``(connection, upgrade, downgrade)`` on a database that is rolled back."""
    with engine.connect() as connection:
        transaction = connection.begin()
        config = _alembic_config()
        config.attributes["connection"] = connection
        yield (
            connection,
            lambda revision: command.upgrade(config, revision),
            lambda revision: command.downgrade(config, revision),
        )
        transaction.rollback()


def stage_value(connection, code: str, column: str):
    return connection.scalar(text(f"SELECT {column} FROM stages WHERE code = :c"), {"c": code})


def test_targets_in_hours_keep_their_value_in_minutes(migrate):
    connection, upgrade, downgrade = migrate
    downgrade("0010")
    connection.execute(text("UPDATE stages SET target_hours = 6 WHERE code = 'valuation'"))

    upgrade("0011")
    assert stage_value(connection, "valuation", "target_minutes") == 360
    assert stage_value(connection, "gate_out", "target_minutes") is None

    # Whole hours cannot hold 90 minutes: rounded up, never down to zero.
    connection.execute(text("UPDATE stages SET target_minutes = 90 WHERE code = 'valuation'"))
    downgrade("0010")
    assert stage_value(connection, "valuation", "target_hours") == 2
