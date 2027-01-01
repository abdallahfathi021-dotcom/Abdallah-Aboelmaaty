"""Compare ``open_stage_visits`` with the event log it is a copy of.

The department boards read the visits that are open now from that table. A
database trigger (migration 0015) keeps it in step with ``stage_events``, so
it can only differ if the trigger was bypassed, for example by restoring data
with triggers disabled. The event log is always right.

    python -m app.open_visits          # report differences, exit status 1 if any
    python -m app.open_visits --fix    # rebuild the table from the event log

The comparison reads the whole event log, so it is not something to run for
every board.
"""

import argparse
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import EventType, OpenStageVisit, StageEvent

# container_id, stage_id, event_id, entered_at
Visit = tuple[int, int, int, datetime]


@dataclass(frozen=True)
class Differences:
    missing: list[Visit]  # open in the event log, not in the table
    extra: list[Visit]  # in the table, not open in the event log

    def __bool__(self) -> bool:
        return bool(self.missing or self.extra)


def visits_in_log(session: Session) -> set[Visit]:
    """The open visits according to the event log.

    A visit is open when the latest event of a container in a stage is an
    ``enter``. Events at the same instant are ordered by id.
    """
    newest_first = func.row_number().over(
        partition_by=(StageEvent.stage_id, StageEvent.container_id),
        order_by=(StageEvent.occurred_at.desc(), StageEvent.id.desc()),
    )
    ranked = select(
        StageEvent.container_id,
        StageEvent.stage_id,
        StageEvent.id,
        StageEvent.occurred_at,
        StageEvent.event_type,
        newest_first.label("position"),
    ).subquery()
    rows = session.execute(
        select(ranked.c.container_id, ranked.c.stage_id, ranked.c.id, ranked.c.occurred_at).where(
            ranked.c.position == 1, ranked.c.event_type == EventType.ENTER
        )
    )
    return {tuple(row) for row in rows}


def _lock(session: Session) -> None:
    # No event may be recorded between reading the log and reading the table.
    session.execute(text("LOCK TABLE stage_events IN SHARE ROW EXCLUSIVE MODE"))


def find_differences(session: Session) -> Differences:
    """Blocks new stage events until the transaction ends; reading goes on."""
    _lock(session)
    log = visits_in_log(session)
    table = {
        tuple(row)
        for row in session.execute(
            select(
                OpenStageVisit.container_id,
                OpenStageVisit.stage_id,
                OpenStageVisit.event_id,
                OpenStageVisit.entered_at,
            )
        )
    }
    return Differences(missing=sorted(log - table), extra=sorted(table - log))


def rebuild(session: Session) -> int:
    """Replace the table's content by what the event log says. Returns the row count."""
    _lock(session)
    visits = visits_in_log(session)
    session.execute(delete(OpenStageVisit))
    session.add_all(
        OpenStageVisit(
            container_id=container_id, stage_id=stage_id, event_id=event_id, entered_at=entered_at
        )
        for container_id, stage_id, event_id, entered_at in visits
    )
    session.flush()
    return len(visits)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fix", action="store_true", help="rebuild the table if it differs")
    args = parser.parse_args(argv)
    with SessionLocal() as session:
        found = find_differences(session)
        if not found:
            print("Open visits match the event log.")
            return 0
        print(
            f"Open visits differ from the event log: "
            f"{len(found.missing)} missing, {len(found.extra)} wrong or no longer open."
        )
        if not args.fix:
            return 1
        print(f"Rebuilt: {rebuild(session)} open visits.")
        session.commit()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
