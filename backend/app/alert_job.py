"""Periodic delay-alert check.

Finds containers over their stage target and containers whose free storage
period is ending, and opens or closes rows in ``alerts`` to match. A delay
that started and ended since the previous run is stored already closed, so
alert history does not depend on how often the check runs. Running it twice
in a row changes nothing the second time.

With a mail server configured, each newly opened alert is then emailed to the
owning department (see ``app.notify``).

Each run ends by deleting login tokens that ended long ago (see ``app.auth``),
because this is the one job that runs regularly.

    python -m app.alert_job          # one check, then exit (for cron)
    python -m app.alert_job --loop   # check every ALERT_CHECK_INTERVAL_SECONDS
"""

import argparse
import logging
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.alerts import (
    STORAGE_STAGE,
    AlertKey,
    OpenAlert,
    RecentExit,
    StoragePolicy,
    due_alerts,
    missed_alerts,
    reconcile,
)
from app.auth import delete_ended_tokens
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.mailer import Mailer
from app.models import Alert, AlertCheck, EventType, Stage, StageEvent
from app.notify import deliver_pending, queue_deliveries
from app.transitions import FINAL_STAGE, LoggedEvent

log = logging.getLogger(__name__)

# Arbitrary constant for pg_advisory_xact_lock, so overlapping runs queue up
# instead of racing each other.
_LOCK_KEY = 4_004_001

# An event is recorded in its own short transaction. One that started just
# before the previous run but committed after it carries a recorded_at a
# little older than that run, so the window looks back this far further.
# Looking at an exit twice is harmless: alerts already stored are skipped.
RECORDING_OVERLAP = timedelta(minutes=10)


@dataclass(frozen=True)
class CheckResult:
    opened: int
    closed: int
    open_now: int
    # Stored already closed: the delay started and ended since the last run.
    missed: int = 0


def storage_policy(settings: Settings) -> StoragePolicy | None:
    if settings.free_storage_days == 0:
        return None
    return StoragePolicy(settings.free_storage_days, settings.storage_warning_days)


def run_check(
    session: Session, now: datetime, storage: StoragePolicy | None, *, email: bool = False
) -> CheckResult:
    """Bring the alerts table in line with the event log at ``now``, and commit.

    With ``email``, the alerts opened by this run are queued for delivery in
    the same transaction. Missed alerts never are: they are already over.
    """
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))

    stages = {s.code: s for s in session.scalars(select(Stage))}
    targets = {code: s.target_minutes for code, s in stages.items() if s.target_minutes is not None}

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

    opened = []
    for item in to_open:
        stage = stages[item.key.stage_code]
        opened.append(
            Alert(
                kind=item.key.kind,
                container_id=item.key.container_id,
                stage_id=stage.id,
                department_id=stage.department_id,
                visit_entered_at=item.visit_entered_at,
                due_at=item.due_at,
                opened_at=item.opened_at,
                target_minutes=item.target_minutes,
            )
        )
    session.add_all(opened)
    session.flush()
    if email:
        queue_deliveries(session, opened)

    missed = _store_missed(session, now, stages, targets, storage)
    session.add(
        AlertCheck(checked_at=now, opened=len(to_open), closed=len(to_close), missed=missed)
    )
    session.commit()
    return CheckResult(len(to_open), len(to_close), len(due), missed)


def _store_missed(
    session: Session,
    now: datetime,
    stages: dict[str, Stage],
    targets: dict[str, int],
    storage: StoragePolicy | None,
) -> int:
    """Store, already closed, the delays no run saw open. Returns how many.

    Only exits that are new since the previous run are looked at: those that
    happened after it, or were recorded after it. The very first run has no
    previous run and looks at nothing, so history from before the check was
    set up is never back-filled.
    """
    previous = session.scalars(select(AlertCheck).order_by(AlertCheck.id.desc()).limit(1)).first()
    exit_stages = set(targets)
    if storage is not None:
        exit_stages.add(FINAL_STAGE)
    if previous is None or not exit_stages:
        return 0

    recent_query = (
        select(StageEvent.container_id, Stage.code, StageEvent.occurred_at)
        .join(Stage, StageEvent.stage_id == Stage.id)
        .where(Stage.code.in_(exit_stages))
        .where(StageEvent.event_type == EventType.EXIT)
        .where(StageEvent.occurred_at <= now)
        .where(
            or_(
                StageEvent.occurred_at > previous.checked_at,
                StageEvent.recorded_at > previous.ran_at - RECORDING_OVERLAP,
            )
        )
    )
    recent = [RecentExit(c, code, at) for c, code, at in session.execute(recent_query)]
    if not recent:
        return 0

    container_ids = {e.container_id for e in recent}
    wanted = exit_stages | ({STORAGE_STAGE} if storage is not None else set())
    events: dict[int, list[LoggedEvent]] = defaultdict(list)
    for container_id, code, event_type, occurred_at in session.execute(
        select(StageEvent.container_id, Stage.code, StageEvent.event_type, StageEvent.occurred_at)
        .join(Stage, StageEvent.stage_id == Stage.id)
        .where(Stage.code.in_(wanted))
        .where(StageEvent.container_id.in_(container_ids))
    ):
        events[container_id].append(LoggedEvent(code, event_type, occurred_at))

    known = session.execute(
        select(Alert.kind, Alert.container_id, Stage.code, Alert.visit_entered_at)
        .join(Stage, Alert.stage_id == Stage.id)
        .where(Alert.container_id.in_(container_ids))
    )
    missed = missed_alerts(events, recent, targets, storage, [tuple(row) for row in known])

    for item in missed:
        stage = stages[item.due.key.stage_code]
        session.add(
            Alert(
                kind=item.due.key.kind,
                container_id=item.due.key.container_id,
                stage_id=stage.id,
                department_id=stage.department_id,
                visit_entered_at=item.due.visit_entered_at,
                due_at=item.due.due_at,
                opened_at=item.due.opened_at,
                closed_at=item.closed_at,
                close_reason=item.reason,
                target_minutes=item.due.target_minutes,
            )
        )
    return len(missed)


def check_once(settings: Settings) -> CheckResult:
    with SessionLocal() as session:
        now = datetime.now(UTC)
        result = run_check(session, now, storage_policy(settings), email=settings.email_enabled)
    log.info(
        "alert check: %d opened, %d closed, %d missed since the last run, %d open",
        result.opened,
        result.closed,
        result.missed,
        result.open_now,
    )
    if settings.email_enabled:
        # Separate from the check: a mail server that is down never stops
        # alerts from being opened and closed.
        with SessionLocal() as session:
            sent = deliver_pending(
                session, now, lambda: Mailer(settings), ZoneInfo(settings.port_timezone)
            )
        log.info(
            "alert email: %d alerts sent in %d emails, %d to try again, %d failed, %d skipped",
            sent.sent,
            sent.emails,
            sent.retry,
            sent.failed,
            sent.skipped,
        )
    # Last, and in its own transaction, so that it can never hold up alerts.
    with SessionLocal() as session:
        deleted = delete_ended_tokens(session, now)
        session.commit()
    if deleted:
        log.info("login tokens: %d deleted that ended long ago", deleted)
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
