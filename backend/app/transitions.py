"""Rules for recording a stage event.

The rules are checked against the container's existing event log before a
new event is written. They are plain functions so they can be tested without
a database.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import EventType, Lane

FINAL_STAGE = "gate_out"
# Clocks in different departments drift; allow a little time in the future.
MAX_CLOCK_SKEW = timedelta(minutes=5)


class TransitionError(ValueError):
    """The event would make the container's path inconsistent."""


@dataclass(frozen=True)
class LoggedEvent:
    stage_code: str
    event_type: EventType
    occurred_at: datetime


def open_stages(events: Iterable[LoggedEvent]) -> dict[str, datetime]:
    """Stages the container is in right now, with the time it entered each."""
    current: dict[str, datetime] = {}
    for event in sorted(events, key=lambda e: e.occurred_at):
        if event.event_type is EventType.ENTER:
            current[event.stage_code] = event.occurred_at
        else:
            current.pop(event.stage_code, None)
    return current


def validate_event(
    history: list[LoggedEvent],
    new: LoggedEvent,
    *,
    red_lane_only: bool,
    lane: Lane | None,
    now: datetime,
) -> None:
    """Raise ``TransitionError`` if ``new`` cannot follow ``history``."""
    if new.occurred_at > now + MAX_CLOCK_SKEW:
        raise TransitionError("event time is in the future")

    if any(e.stage_code == FINAL_STAGE and e.event_type is EventType.EXIT for e in history):
        raise TransitionError("container has already left the port")

    same_stage = [e for e in history if e.stage_code == new.stage_code]
    if same_stage and new.occurred_at < max(e.occurred_at for e in same_stage):
        raise TransitionError("event is earlier than the last event recorded for this stage")

    entered_at = open_stages(history).get(new.stage_code)

    if new.event_type is EventType.ENTER:
        if entered_at is not None:
            raise TransitionError("container is already in this stage")
        if red_lane_only and lane is not None and lane is not Lane.RED:
            raise TransitionError(f"stage applies to the red lane only, container is {lane}")
    else:
        if entered_at is None:
            raise TransitionError("container is not in this stage")
        if new.occurred_at < entered_at:
            raise TransitionError("exit is earlier than entry")
