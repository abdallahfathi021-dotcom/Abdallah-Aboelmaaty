"""Department dashboard: which containers are in a department's stages now.

Everything here is derived from the stage event log; there is no separate
"current stage" table that could drift from the log. The work is done in
SQL so that a board reads one row per (container, stage) pair and the day's
events, not every event ever recorded for the department's stages.

A visit is open when the latest event of a container in a stage is an
``enter``: an enter event with no later event for that container and stage.
The transition rules (``app.transitions``) make enter and exit alternate per
stage, so that ``enter`` is also when the open visit began, the same answer
``app.dwell.build_visits`` gives from the full history. Events at the same
instant are ordered by id, the order they were recorded.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.lanes import has_lane
from app.models import Container, EventType, Lane, StageEvent


@dataclass(frozen=True)
class BoardFilter:
    """Which containers a board shows. Applies to the list and the counts."""

    stage_ids: Sequence[int]
    lane: Lane | None = None
    shipment_id: int | None = None


@dataclass(frozen=True)
class OpenVisit:
    """A container that is in one of the department's stages right now."""

    container_id: int
    stage_id: int
    entered_at: datetime

    def dwell(self, now: datetime) -> timedelta:
        return now - self.entered_at


@dataclass(frozen=True)
class StageCounts:
    stage_id: int
    in_stage_now: int = 0
    entered_on_day: int = 0
    left_on_day: int = 0


@dataclass(frozen=True)
class Board:
    visits: list[OpenVisit]  # longest dwell first, at most ``limit``
    total: int  # all open visits, before the limit
    counts: list[StageCounts]  # in the order of ``BoardFilter.stage_ids``


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Start (inclusive) and end (exclusive) of a calendar day in the port's time zone."""
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start, end


def _filtered(query: Select, board: BoardFilter) -> Select:
    query = query.where(StageEvent.stage_id.in_(board.stage_ids))
    if board.shipment_id is None and board.lane is None:
        return query
    query = query.join(Container, StageEvent.container_id == Container.id)
    if board.shipment_id is not None:
        query = query.where(Container.shipment_id == board.shipment_id)
    if board.lane is not None:
        query = query.where(has_lane(Container.shipment_id, board.lane))
    return query


def open_visits(board: BoardFilter):
    """Subquery of the open visits: container_id, stage_id and entered_at.

    An enter event with no later event for the same container and stage.
    """
    later = aliased(StageEvent)
    has_later_event = (
        select(later.id)
        .where(
            later.container_id == StageEvent.container_id,
            later.stage_id == StageEvent.stage_id,
            tuple_(later.occurred_at, later.id) > tuple_(StageEvent.occurred_at, StageEvent.id),
        )
        .exists()
    )
    return _filtered(
        select(
            StageEvent.container_id,
            StageEvent.stage_id,
            StageEvent.occurred_at.label("entered_at"),
        ).where(StageEvent.event_type == EventType.ENTER, ~has_later_event),
        board,
    ).subquery("open_visits")


def department_board(
    session: Session,
    board: BoardFilter,
    day_start: datetime,
    day_end: datetime,
    limit: int,
) -> Board:
    """Open visits (oldest first) and per-stage counts for a department's stages.

    Entries and exits are counted as events, so a container that visits the
    same stage twice in one day counts twice.
    """
    # All open visits are read: there are only as many as containers in the
    # department's stages right now, and the total and per-stage counts need
    # them all. Sorting and limiting here also keeps PostgreSQL from choosing
    # a plan that walks the whole event history in time order to fill a LIMIT.
    visits = open_visits(board)
    every_visit = sorted(
        (
            OpenVisit(container_id, stage_id, entered_at)
            for container_id, stage_id, entered_at in session.execute(select(visits))
        ),
        key=lambda v: (v.entered_at, v.container_id, v.stage_id),
    )
    now_counts = Counter(v.stage_id for v in every_visit)

    day_counts: dict[tuple[int, EventType], int] = {
        (stage_id, event_type): count
        for stage_id, event_type, count in session.execute(
            _filtered(
                select(StageEvent.stage_id, StageEvent.event_type, func.count())
                .where(StageEvent.occurred_at >= day_start, StageEvent.occurred_at < day_end)
                .group_by(StageEvent.stage_id, StageEvent.event_type),
                board,
            )
        )
    }

    counts = [
        StageCounts(
            stage_id,
            now_counts.get(stage_id, 0),
            day_counts.get((stage_id, EventType.ENTER), 0),
            day_counts.get((stage_id, EventType.EXIT), 0),
        )
        for stage_id in board.stage_ids
    ]
    return Board(every_visit[:limit], len(every_visit), counts)
