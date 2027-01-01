"""Migrations that change data, run against rows written before them.

Each test migrates inside a transaction that is rolled back, so the schema the
other tests use is left alone.
"""

import random
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import inspect, text, update
from sqlalchemy.orm import Session

from app.alert_job import run_check
from app.alerts import StoragePolicy
from app.auth import issue_token
from app.db import Base
from app.models import Department, LoginFailure, UserRole
from app.seed_demo import seed
from app.users import create_user
from tests.conftest import TEST_PASSWORD, _alembic_config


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


def add_container(connection, number: str, events: list[tuple[str, str, int]]) -> int:
    """A container with ``(stage, enter or exit, minutes after 08:00)`` events."""
    container_id = connection.scalar(
        text("INSERT INTO containers (number) VALUES (:n) RETURNING id"), {"n": number}
    )
    for stage, event_type, minutes in events:
        connection.execute(
            text(
                "INSERT INTO stage_events (container_id, stage_id, event_type, occurred_at)"
                " SELECT :c, id, CAST(:e AS event_type),"
                " timestamptz '2026-03-01 08:00+00' + make_interval(mins => :m)"
                " FROM stages WHERE code = :s"
            ),
            {"c": container_id, "s": stage, "e": event_type, "m": minutes},
        )
    return container_id


def events_of(connection, container_id: int) -> list[tuple[str, str, int]]:
    rows = connection.execute(
        text(
            "SELECT s.code, e.event_type,"
            " extract(epoch FROM e.occurred_at - timestamptz '2026-03-01 08:00+00')::int / 60"
            " FROM stage_events e JOIN stages s ON s.id = e.stage_id"
            " WHERE e.container_id = :c ORDER BY e.occurred_at, e.id"
        ),
        {"c": container_id},
    )
    return [tuple(row) for row in rows]


def stage_order(connection) -> list[tuple[int, str]]:
    return [
        tuple(r) for r in connection.execute(text("SELECT sequence, code FROM stages ORDER BY 1"))
    ]


def test_xray_stage_is_split_and_open_visits_become_queue(migrate):
    connection, upgrade, downgrade = migrate
    downgrade("0011")
    before = stage_order(connection)
    connection.execute(text("UPDATE stages SET target_minutes = 360 WHERE code = 'xray_scan'"))
    waiting = add_container(connection, "ZZZU9000001", [("xray_scan", "enter", 60)])
    done = [("xray_scan", "enter", 60), ("xray_scan", "exit", 180)]
    finished = add_container(connection, "ZZZU9000002", done)
    again = add_container(connection, "ZZZU9000003", [*done, ("xray_scan", "enter", 300)])

    upgrade("0012")
    order = stage_order(connection)
    assert [sequence for sequence, _ in order] == list(range(1, 15))
    assert order[5:8] == [(6, "physical_inspection"), (7, "xray_queue"), (8, "xray_scan")]
    assert stage_value(connection, "xray_scan", "target_minutes") == 5
    assert stage_value(connection, "xray_queue", "target_minutes") is None
    assert stage_value(connection, "physical_inspection", "target_minutes") is None

    assert events_of(connection, waiting) == [("xray_queue", "enter", 60)]
    # Nobody recorded when these scans began, so they are left as they were.
    assert events_of(connection, finished) == done
    assert events_of(connection, again) == [*done, ("xray_queue", "enter", 300)]

    (changes,) = connection.scalars(
        text("SELECT changes FROM audit_log WHERE entity_key = 'xray_scan'")
    )
    assert changes == {"target_minutes": {"old": 360, "new": 5}}

    downgrade("0011")
    assert stage_order(connection) == before
    assert events_of(connection, waiting) == [("xray_scan", "enter", 60)]


def test_downgrade_joins_queue_and_scan_into_one_visit(migrate):
    connection, _, downgrade = migrate
    scanned = add_container(
        connection,
        "ZZZU9000001",
        [
            ("xray_queue", "enter", 60),
            ("xray_queue", "exit", 170),
            ("xray_scan", "enter", 170),
            ("xray_scan", "exit", 180),
        ],
    )
    connection.execute(
        text(
            "INSERT INTO alerts (kind, container_id, stage_id, department_id,"
            " visit_entered_at, due_at, opened_at)"
            " SELECT 'stage_over_target', :c, id, department_id, now(), now(), now()"
            " FROM stages WHERE code IN ('xray_queue', 'xray_scan')"
        ),
        {"c": scanned},
    )

    downgrade("0011")
    assert events_of(connection, scanned) == [
        ("xray_scan", "enter", 60),
        ("xray_scan", "exit", 180),
    ]
    assert stage_value(connection, "xray_scan", "target_minutes") is None
    alerts = connection.execute(
        text("SELECT s.code, a.closed_at IS NULL FROM alerts a JOIN stages s ON s.id = a.stage_id")
    )
    assert [tuple(row) for row in alerts] == [("xray_scan", False)] * 2


def count(connection, table: str) -> int:
    return connection.scalar(text(f"SELECT count(*) FROM {table}"))


def test_removing_the_stages_removes_their_events_but_keeps_containers(migrate):
    connection, upgrade, downgrade = migrate
    reference = stage_order(connection)
    downgrade("0002")
    inspected = [("physical_inspection", "enter", 0), ("physical_inspection", "exit", 90)]
    add_container(connection, "ZZZU9000001", [*inspected, ("xray_scan", "enter", 120)])

    downgrade("0001")
    assert count(connection, "stages") == count(connection, "departments") == 0
    assert count(connection, "stage_events") == 0
    assert count(connection, "containers") == 1

    upgrade("head")
    assert stage_order(connection) == reference
    assert count(connection, "containers") == 1


def fill_every_table(connection) -> None:
    """Synthetic data in every table, as a database in use would have."""
    now = datetime(2026, 3, 1, 8, tzinfo=UTC)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
        user = create_user(
            session,
            username="test-migrations",
            password=TEST_PASSWORD,
            role=UserRole.DEPARTMENT,
            department_code="customs_xray",
            actor=None,
        )
        issue_token(session, user, timedelta(hours=1))
        session.add(LoginFailure(user_id=user.id, occurred_at=now))
        session.execute(update(Department).values(alert_email="department@example.com"))
        seed(session, 150, random.Random(11), now)  # enough for an X-ray suspicion
        run_check(session, now, StoragePolicy(free_days=3, warning_days=1), email=True)


def test_database_in_use_can_be_downgraded_to_base_and_upgraded_again(migrate):
    connection, upgrade, downgrade = migrate
    reference = stage_order(connection)
    fill_every_table(connection)
    # A new table must be filled above too, or its downgrade is not tested.
    empty = [table for table in Base.metadata.tables if count(connection, table) == 0]
    assert empty == []

    downgrade("base")
    assert inspect(connection).get_table_names() == ["alembic_version"]
    assert inspect(connection).get_enums() == []

    upgrade("head")
    assert stage_order(connection) == reference
    assert count(connection, "containers") == 0


def test_open_visits_are_filled_from_the_events_already_recorded(migrate):
    connection, upgrade, downgrade = migrate
    downgrade("0014")
    visit = [("valuation", "enter", 0), ("valuation", "exit", 60)]
    add_container(connection, "ZZZU9000001", visit)
    returned = add_container(connection, "ZZZU9000002", [*visit, ("valuation", "enter", 90)])

    upgrade("0015")
    rows = connection.execute(
        text(
            "SELECT v.container_id, s.code, e.occurred_at = v.entered_at, e.event_type"
            " FROM open_stage_visits v JOIN stages s ON s.id = v.stage_id"
            " JOIN stage_events e ON e.id = v.event_id"
        )
    )
    assert [tuple(row) for row in rows] == [(returned, "valuation", True, "enter")]

    # Kept in step from then on.
    connection.execute(text("DELETE FROM stage_events"))
    assert count(connection, "open_stage_visits") == 0


def test_old_holds_keep_the_movement_officer_and_new_ones_the_committee_head(migrate):
    connection, upgrade, downgrade = migrate
    fill_every_table(connection)
    connection.execute(text("DELETE FROM holds WHERE closed_at IS NULL"))
    signed = "SELECT count(*) FROM holds WHERE {} IS NOT NULL"
    lifted = count(connection, "holds")
    assert lifted > 0
    assert connection.scalar(text(signed.format("committee_head"))) == lifted

    downgrade("0015")
    assert connection.scalar(text(signed.format("movement_officer"))) == lifted
    upgrade("0016")
    assert connection.scalar(text(signed.format("movement_officer"))) == lifted
    assert connection.scalar(text(signed.format("committee_head"))) == 0
