"""Dwell-time calculation from a container's stage event log.

A *visit* is one stay in a stage, from its enter event to its exit event.
A container can visit a stage more than once, and can be in several stages
at the same time (for example agency review alongside valuation).

*Waiting time* is time inside the tracked window when the container was in
no stage at all: the gaps between one department finishing and the next one
starting, which the study identifies as where most release time is lost.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import EventType
from app.transitions import FINAL_STAGE, LoggedEvent


@dataclass(frozen=True)
class StageVisit:
    stage_code: str
    entered_at: datetime
    exited_at: datetime | None
    # What the department recorded when the container left (the X-ray
    # endorsement, for a scan).
    outcome: str | None = None
    # Who recorded the entry and the exit, where known.
    entered_by: str | None = None
    exited_by: str | None = None

    @property
    def is_open(self) -> bool:
        return self.exited_at is None

    def dwell(self, now: datetime) -> timedelta:
        return (self.exited_at or now) - self.entered_at


@dataclass(frozen=True)
class Timeline:
    visits: list[StageVisit]
    started_at: datetime | None
    completed_at: datetime | None
    elapsed: timedelta
    waiting: timedelta
    stage_totals: dict[str, timedelta]
    now: datetime

    @property
    def current(self) -> list[StageVisit]:
        return [v for v in self.visits if v.is_open]


def build_visits(events: Iterable[LoggedEvent]) -> list[StageVisit]:
    """Pair enter and exit events into visits, ordered by entry time."""
    visits: list[StageVisit] = []
    entries: dict[str, LoggedEvent] = {}
    for event in sorted(events, key=lambda e: e.occurred_at):
        if event.event_type is EventType.ENTER:
            entries.setdefault(event.stage_code, event)
        elif event.stage_code in entries:
            entry = entries.pop(event.stage_code)
            visits.append(
                StageVisit(
                    event.stage_code,
                    entry.occurred_at,
                    event.occurred_at,
                    event.outcome,
                    entered_by=entry.recorded_by,
                    exited_by=event.recorded_by,
                )
            )
    visits.extend(
        StageVisit(code, entry.occurred_at, None, entered_by=entry.recorded_by)
        for code, entry in entries.items()
    )
    return sorted(visits, key=lambda v: v.entered_at)


def covered(intervals: list[tuple[datetime, datetime]]) -> timedelta:
    """Total length of the union of the intervals."""
    covered = timedelta()
    current_start: datetime | None = None
    current_end: datetime | None = None
    for start, end in sorted(intervals):
        if current_end is None or start > current_end:
            if current_end is not None:
                covered += current_end - current_start
            current_start, current_end = start, end
        else:
            current_end = max(current_end, end)
    if current_end is not None:
        covered += current_end - current_start
    return covered


def build_timeline(events: Iterable[LoggedEvent], now: datetime) -> Timeline:
    visits = build_visits(events)
    if not visits:
        return Timeline([], None, None, timedelta(), timedelta(), {}, now)

    completed_at = next(
        (v.exited_at for v in reversed(visits) if v.stage_code == FINAL_STAGE and v.exited_at),
        None,
    )
    started_at = visits[0].entered_at
    end = completed_at or now
    elapsed = max(end - started_at, timedelta())

    intervals = [(v.entered_at, min(v.exited_at or end, end)) for v in visits]
    waiting = max(elapsed - covered(intervals), timedelta())

    totals: dict[str, timedelta] = {}
    for visit in visits:
        totals[visit.stage_code] = totals.get(visit.stage_code, timedelta()) + visit.dwell(end)

    return Timeline(visits, started_at, completed_at, elapsed, waiting, totals, now)
