"""Department dashboard: which containers are in a department's stages now.

Open visits come from ``open_stage_visits``, which holds one row per container
and stage it is in right now, so the board costs the same after years of
history. The stage event log stays the source of truth: a database trigger
updates that table in the transaction that records an event, and
``app.open_visits`` checks one against the other. The counts for a day are
read from the log itself, through the index on the event time.

A visit is open when the latest event of a container in a stage is an
``enter``. The transition rules (``app.transitions``) make enter and exit
alternate per stage, so that ``enter`` is also when the open visit began, the
same answer ``app.dwell.build_visits`` gives from the full history. Events at
the same instant are ordered by id, the order they were recorded.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.lanes import has_lane
from app.models import Container, EventType, Lane, OpenStageVisit, StageEvent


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


def _filtered(
    query: Select, board: BoardFilter, source: type[StageEvent] | type[OpenStageVisit]
) -> Select:
    query = query.where(source.stage_id.in_(board.stage_ids))
    if board.shipment_id is None and board.lane is None:
        return query
    query = query.join(Container, source.container_id == Container.id)
    if board.shipment_id is not None:
        query = query.where(Container.shipment_id == board.shipment_id)
    if board.lane is not None:
        query = query.where(has_lane(Container.shipment_id, board.lane))
    return query


def open_visits(board: BoardFilter):
    """Subquery of the open visits: container_id, stage_id and entered_at."""
    return _filtered(
        select(OpenStageVisit.container_id, OpenStageVisit.stage_id, OpenStageVisit.entered_at),
        board,
        OpenStageVisit,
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
    # them all.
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
                StageEvent,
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
