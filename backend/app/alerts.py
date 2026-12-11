"""Which delay alerts should be open right now, worked out from the event log.

Two kinds of alert are raised:

* ``stage_over_target``: a container has been in a stage longer than that
  stage's target time. It opens at the moment the target was crossed and
  closes when the container leaves the stage.
* ``free_storage_ending``: the free storage period that starts when a
  container is discharged into the yard is about to end (or has ended) and
  the container is still in the port. It closes at gate-out.

The functions here are pure, so they can be tested without a database. The
periodic job in ``app.alert_job`` loads the events, calls ``due_alerts`` and
``reconcile``, and writes the result.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.dwell import build_visits
from app.models import AlertKind, EventType
from app.transitions import FINAL_STAGE, LoggedEvent

# The free storage period starts when the container enters the terminal yard.
STORAGE_STAGE = "discharge_and_yard"


class CloseReason:
    LEFT_STAGE = "left_stage"
    GATED_OUT = "gated_out"
    # The target was raised or removed, or the storage settings changed.
    NO_LONGER_DUE = "no_longer_due"


@dataclass(frozen=True)
class StoragePolicy:
    """Free storage days at the port, and how many days before the end to warn."""

    free_days: int
    warning_days: int

    def __post_init__(self) -> None:
        if self.free_days < 1:
            raise ValueError("free storage days must be at least 1")
        if not 0 <= self.warning_days <= self.free_days:
            raise ValueError("warning days must be between 0 and the free storage days")


@dataclass(frozen=True)
class AlertKey:
    """At most one alert of a kind is open per container and stage."""

    kind: AlertKind
    container_id: int
    stage_code: str


@dataclass(frozen=True)
class DueAlert:
    key: AlertKey
    # Entry into the stage (or into the yard, for storage) the alert is about.
    visit_entered_at: datetime
    # The target deadline, or the end of the free storage period.
    due_at: datetime
    # When the alert became due: the deadline for a stage, the start of the
    # warning window for storage. Independent of when the job happened to run.
    opened_at: datetime
    target_hours: int | None = None


@dataclass(frozen=True)
class OpenAlert:
    """An alert already stored as open."""

    id: int
    key: AlertKey
    visit_entered_at: datetime


@dataclass(frozen=True)
class Closing:
    alert_id: int
    closed_at: datetime
    reason: str


def gated_out_at(events: Iterable[LoggedEvent]) -> datetime | None:
    exits = [
        e.occurred_at
        for e in events
        if e.stage_code == FINAL_STAGE and e.event_type is EventType.EXIT
    ]
    return min(exits, default=None)


def due_alerts(
    events_by_container: Mapping[int, list[LoggedEvent]],
    targets: Mapping[str, int],
    storage: StoragePolicy | None,
    now: datetime,
) -> dict[AlertKey, DueAlert]:
    """Every alert that should be open at ``now``, keyed by container and stage.

    ``targets`` maps stage codes to target hours; stages without a target are
    left out and never raise an over-target alert. Containers that have left
    the port raise nothing.
    """
    due: dict[AlertKey, DueAlert] = {}
    for container_id, events in events_by_container.items():
        if gated_out_at(events) is not None:
            continue

        for visit in build_visits(events):
            hours = targets.get(visit.stage_code)
            if not visit.is_open or hours is None:
                continue
            deadline = visit.entered_at + timedelta(hours=hours)
            if now > deadline:
                key = AlertKey(AlertKind.STAGE_OVER_TARGET, container_id, visit.stage_code)
                due[key] = DueAlert(key, visit.entered_at, deadline, deadline, hours)

        if storage is None:
            continue
        yard_entries = [
            e.occurred_at
            for e in events
            if e.stage_code == STORAGE_STAGE and e.event_type is EventType.ENTER
        ]
        if not yard_entries:
            continue
        discharged_at = min(yard_entries)
        free_until = discharged_at + timedelta(days=storage.free_days)
        warn_from = free_until - timedelta(days=storage.warning_days)
        if now >= warn_from:
            key = AlertKey(AlertKind.FREE_STORAGE_ENDING, container_id, STORAGE_STAGE)
            due[key] = DueAlert(key, discharged_at, free_until, warn_from)

    return due


def _closing_time(
    alert: OpenAlert, events: list[LoggedEvent], now: datetime
) -> tuple[datetime, str]:
    """When and why an open alert that is no longer due stopped being due."""
    gate_out = gated_out_at(events)
    if alert.key.kind is AlertKind.STAGE_OVER_TARGET:
        visit = next(
            (
                v
                for v in build_visits(events)
                if v.stage_code == alert.key.stage_code and v.entered_at == alert.visit_entered_at
            ),
            None,
        )
        if visit is not None and visit.exited_at is not None:
            return visit.exited_at, CloseReason.LEFT_STAGE
    if gate_out is not None:
        return gate_out, CloseReason.GATED_OUT
    return now, CloseReason.NO_LONGER_DUE


def reconcile(
    open_alerts: Iterable[OpenAlert],
    due: Mapping[AlertKey, DueAlert],
    events_by_container: Mapping[int, list[LoggedEvent]],
    now: datetime,
) -> tuple[list[DueAlert], list[Closing]]:
    """Compare stored open alerts with what is due: what to open, what to close.

    An open alert stays open while the same visit is still due. If the
    container left the stage and came back, the old alert is closed and a
    new one is opened for the new visit.
    """
    to_close: list[Closing] = []
    still_open: set[AlertKey] = set()
    for alert in open_alerts:
        current = due.get(alert.key)
        if current is not None and current.visit_entered_at == alert.visit_entered_at:
            still_open.add(alert.key)
            continue
        events = events_by_container.get(alert.key.container_id, [])
        closed_at, reason = _closing_time(alert, events, now)
        to_close.append(Closing(alert.id, closed_at, reason))

    to_open = [d for key, d in due.items() if key not in still_open]
    return to_open, to_close
