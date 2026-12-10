"""Department dashboard: which containers are in a department's stages now.

Everything here is derived from the stage event log through
``app.dwell.build_visits``; there is no separate "current stage" table that
could drift from the log.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.dwell import StageVisit, build_visits
from app.models import EventType
from app.transitions import LoggedEvent


@dataclass(frozen=True)
class OpenVisit:
    """A container that is in one of the department's stages right now."""

    container_id: int
    visit: StageVisit

    def dwell(self, now: datetime) -> timedelta:
        return self.visit.dwell(now)


@dataclass(frozen=True)
class StageCounts:
    stage_code: str
    in_stage_now: int = 0
    entered_on_day: int = 0
    left_on_day: int = 0


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Start (inclusive) and end (exclusive) of a calendar day in the port's time zone."""
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start, end


def open_visits(
    events_by_container: Mapping[int, Iterable[LoggedEvent]], stage_codes: set[str]
) -> list[OpenVisit]:
    """Open visits in the given stages, longest dwell (earliest entry) first."""
    result = [
        OpenVisit(container_id, visit)
        for container_id, events in events_by_container.items()
        for visit in build_visits(events)
        if visit.is_open and visit.stage_code in stage_codes
    ]
    return sorted(result, key=lambda v: (v.visit.entered_at, v.container_id))


def stage_counts(
    stage_codes: list[str],
    events: Iterable[LoggedEvent],
    current: Iterable[OpenVisit],
    day_start: datetime,
    day_end: datetime,
) -> list[StageCounts]:
    """Per stage: containers in it now, and enter/exit events during the day.

    Entries and exits are counted as events, so a container that visits the
    same stage twice in one day counts twice.
    """
    now_counts = dict.fromkeys(stage_codes, 0)
    for open_visit in current:
        if open_visit.visit.stage_code in now_counts:
            now_counts[open_visit.visit.stage_code] += 1

    entered = dict.fromkeys(stage_codes, 0)
    left = dict.fromkeys(stage_codes, 0)
    for event in events:
        if event.stage_code not in entered or not day_start <= event.occurred_at < day_end:
            continue
        if event.event_type is EventType.ENTER:
            entered[event.stage_code] += 1
        else:
            left[event.stage_code] += 1

    return [StageCounts(code, now_counts[code], entered[code], left[code]) for code in stage_codes]
