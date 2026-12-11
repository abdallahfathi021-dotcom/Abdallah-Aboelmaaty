"""Periodic delay-alert check.

Finds containers over their stage target and containers whose free storage
period is ending, and opens or closes rows in ``alerts`` to match. Running
it twice in a row changes nothing the second time.

    python -m app.alert_job          # one check, then exit (for cron)
    python -m app.alert_job --loop   # check every ALERT_CHECK_INTERVAL_SECONDS
"""

import argparse
import logging
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, aliased

from app.alerts import (
    STORAGE_STAGE,
    AlertKey,
    OpenAlert,
    StoragePolicy,
    due_alerts,
    reconcile,
)
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import Alert, EventType, Stage, StageEvent
from app.transitions import FINAL_STAGE, LoggedEvent

log = logging.getLogger(__name__)

# Arbitrary constant for pg_advisory_xact_lock, so overlapping runs queue up
# instead of racing each other.
_LOCK_KEY = 4_004_001


@dataclass(frozen=True)
class CheckResult:
    opened: int
    closed: int
    open_now: int


def storage_policy(settings: Settings) -> StoragePolicy | None:
    if settings.free_storage_days == 0:
        return None
    return StoragePolicy(settings.free_storage_days, settings.storage_warning_days)


def run_check(session: Session, now: datetime, storage: StoragePolicy | None) -> CheckResult:
    """Bring the alerts table in line with the event log at ``now``, and commit."""
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))

    stages = {s.code: s for s in session.scalars(select(Stage))}
    targets = {code: s.target_hours for code, s in stages.items() if s.target_hours is not None}

    stored = list(session.scalars(select(Alert).where(Alert.closed_at.is_(None))))
    by_id = {s.id: s for s in stages.values()}
    open_alerts = [
        OpenAlert(
            a.id, AlertKey(a.kind, a.container_id, by_id[a.stage_id].code), a.visit_entered_at
        )
        for a in stored
    ]

    # Only containers still in the port can be due, plus those with an open
    # alert (which may need closing). Only the stages that matter are read.
    gate = aliased(StageEvent)
    gated_out = exists().where(
        gate.container_id == StageEvent.container_id,
        gate.stage_id == stages[FINAL_STAGE].id,
        gate.event_type == EventType.EXIT,
    )
    wanted = set(targets) | {FINAL_STAGE}
    if storage is not None:
        wanted.add(STORAGE_STAGE)
    query = (
        select(StageEvent.container_id, Stage.code, StageEvent.event_type, StageEvent.occurred_at)
        .join(Stage, StageEvent.stage_id == Stage.id)
        .where(Stage.code.in_(wanted))
        .where(~gated_out | StageEvent.container_id.in_({a.key.container_id for a in open_alerts}))
    )
    events: dict[int, list[LoggedEvent]] = defaultdict(list)
    for container_id, code, event_type, occurred_at in session.execute(query):
        events[container_id].append(LoggedEvent(code, event_type, occurred_at))

    due = due_alerts(events, targets, storage, now)
    to_open, to_close = reconcile(open_alerts, due, events, now)

    stored_by_id = {a.id: a for a in stored}
    for closing in to_close:
        alert = stored_by_id[closing.alert_id]
        alert.closed_at = closing.closed_at
        alert.close_reason = closing.reason
    # Closing first frees the (kind, container, stage) slot for a new visit.
    session.flush()

    for item in to_open:
        stage = stages[item.key.stage_code]
        session.add(
            Alert(
                kind=item.key.kind,
                container_id=item.key.container_id,
                stage_id=stage.id,
                department_id=stage.department_id,
                visit_entered_at=item.visit_entered_at,
                due_at=item.due_at,
                opened_at=item.opened_at,
                target_hours=item.target_hours,
            )
        )
    session.commit()
    return CheckResult(len(to_open), len(to_close), len(due))


def check_once(settings: Settings) -> CheckResult:
    with SessionLocal() as session:
        result = run_check(session, datetime.now(UTC), storage_policy(settings))
    log.info(
        "alert check: %d opened, %d closed, %d open",
        result.opened,
        result.closed,
        result.open_now,
    )
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--loop", action="store_true", help="keep running at the set interval")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    settings = get_settings()
    if not args.loop:
        check_once(settings)
        return
    while True:
        try:
            check_once(settings)
        except Exception:
            # Keep the loop alive through a database restart; the next run
            # catches up because alerts are derived from the log.
            log.exception("alert check failed")
        time.sleep(settings.alert_check_interval_seconds)


if __name__ == "__main__":
    main()
