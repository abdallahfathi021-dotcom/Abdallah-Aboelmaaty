"""Rules for recording a stage event.

The rules are checked against the container's existing event log before a
new event is written. They are plain functions so they can be tested without
a database.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import EventType, InspectionResult, Lane, XrayEndorsement

FINAL_STAGE = "gate_out"
INSPECTION_STAGE = "physical_inspection"
XRAY_QUEUE_STAGE = "xray_queue"
XRAY_STAGE = "xray_scan"
RELEASE_STAGE = "customs_release"
# Clocks in different departments drift; allow a little time in the future.
MAX_CLOCK_SKEW = timedelta(minutes=5)


class TransitionError(ValueError):
    """The event would make the container's path inconsistent."""


@dataclass(frozen=True)
class LoggedEvent:
    stage_code: str
    event_type: EventType
    occurred_at: datetime
    outcome: str | None = None
    # Username, for showing who recorded it. No rule depends on it.
    recorded_by: str | None = None


def open_stages(events: Iterable[LoggedEvent]) -> dict[str, datetime]:
    """Stages the container is in right now, with the time it entered each."""
    current: dict[str, datetime] = {}
    for event in sorted(events, key=lambda e: e.occurred_at):
        if event.event_type is EventType.ENTER:
            current[event.stage_code] = event.occurred_at
        else:
            current.pop(event.stage_code, None)
    return current


def xray_endorsement(event: LoggedEvent) -> XrayEndorsement | None:
    """The endorsement on an X-ray exit, or None for any other event.

    Events recorded before endorsements were required carry free text; they
    count as no endorsement.
    """
    if event.stage_code != XRAY_STAGE or event.event_type is not EventType.EXIT:
        return None
    try:
        return XrayEndorsement(event.outcome)
    except ValueError:
        return None


def pending_return_inspection(history: Iterable[LoggedEvent]) -> XrayEndorsement | None:
    """The X-ray endorsement still waiting for its return to physical inspection.

    After "densities" or "suspicion" the container goes back to physical
    inspection and is opened in the yard. This returns that endorsement until
    a later physical inspection visit has been exited, and None otherwise.
    """
    pending: XrayEndorsement | None = None
    for event in sorted(history, key=lambda e: e.occurred_at):
        endorsement = xray_endorsement(event)
        if endorsement is not None:
            pending = endorsement if endorsement.needs_return_inspection else None
        elif event.stage_code == INSPECTION_STAGE and event.event_type is EventType.EXIT:
            pending = None
    return pending


def inspection_result(outcome: str | None) -> InspectionResult | None:
    """The result in an inspection exit's outcome, or None for free text or nothing."""
    try:
        return InspectionResult(outcome)
    except ValueError:
        return None


def finished_returns(
    history: Iterable[LoggedEvent],
) -> Iterator[tuple[XrayEndorsement, LoggedEvent]]:
    """Each return inspection that has ended: the endorsement behind it, and its exit.

    Only the first inspection exit after a scan counts, so one endorsement
    never gives two returns.
    """
    pending: XrayEndorsement | None = None
    for event in sorted(history, key=lambda e: e.occurred_at):
        endorsement = xray_endorsement(event)
        if endorsement is not None:
            pending = endorsement if endorsement.needs_return_inspection else None
        elif event.stage_code == INSPECTION_STAGE and event.event_type is EventType.EXIT:
            if pending is not None:
                yield pending, event
            pending = None


def return_after_xray(
    history: Iterable[LoggedEvent], inspection_entered_at: datetime
) -> XrayEndorsement | None:
    """Why a physical inspection visit is a return after X-ray, if it is one.

    The latest X-ray endorsement before the visit began, when it was
    densities or suspicion. None for the first inspection, before any scan.
    """
    latest: XrayEndorsement | None = None
    for event in sorted(history, key=lambda e: e.occurred_at):
        if event.occurred_at > inspection_entered_at:
            break
        latest = xray_endorsement(event) or latest
    if latest is None or not latest.needs_return_inspection:
        return None
    return latest


def validate_event(
    history: list[LoggedEvent],
    new: LoggedEvent,
    *,
    red_lane_only: bool,
    lane: Lane | None,
    now: datetime,
    has_open_hold: bool = False,
    agency_blocker: str | None = None,
) -> None:
    """Raise ``TransitionError`` if ``new`` cannot follow ``history``.

    ``has_open_hold`` says whether the container has a hold that is not
    closed yet (an X-ray suspicion); release is refused while it does.
    ``agency_blocker`` says why the regulatory agencies do not allow release
    yet (:func:`app.agency_reviews.release_blocker`).
    """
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
        _check_order(history, new, has_open_hold=has_open_hold, agency_blocker=agency_blocker)
    else:
        if entered_at is None:
            raise TransitionError("container is not in this stage")
        if new.occurred_at < entered_at:
            raise TransitionError("exit is earlier than entry")
        if new.stage_code == XRAY_STAGE and xray_endorsement(new) is None:
            allowed = ", ".join(e.value for e in XrayEndorsement)
            raise TransitionError(f"X-ray exit needs an endorsement as outcome: one of {allowed}")
        if new.stage_code == INSPECTION_STAGE and inspection_result(new.outcome) is None:
            endorsement = pending_return_inspection(
                e for e in history if e.occurred_at <= new.occurred_at
            )
            if endorsement is not None:
                allowed = ", ".join(r.value for r in InspectionResult)
                raise TransitionError(
                    f"this inspection is a return after an X-ray endorsed {endorsement}: "
                    f"its exit needs a result as outcome, one of {allowed}"
                )


def _check_order(
    history: list[LoggedEvent],
    new: LoggedEvent,
    *,
    has_open_hold: bool,
    agency_blocker: str | None,
) -> None:
    """Damietta order: physical inspection, X-ray queue, X-ray scan, release.

    Inspection always starts before X-ray (a sample is taken first). After an
    X-ray endorsement of densities or suspicion the container returns to
    inspection, and release waits until that return visit is finished and,
    for a suspicion, until the hold is closed. It also waits for every
    regulatory agency that drew a sample.
    """
    if new.stage_code in (XRAY_QUEUE_STAGE, XRAY_STAGE):
        inspected = any(
            e.stage_code == INSPECTION_STAGE
            and e.event_type is EventType.EXIT
            and e.occurred_at <= new.occurred_at
            for e in history
        )
        if not inspected:
            raise TransitionError("X-ray needs a finished physical inspection first")
        if new.stage_code == XRAY_QUEUE_STAGE:
            _check_queue_entry(history, new)
        else:
            _check_scan_start(history, new)
    elif new.stage_code == RELEASE_STAGE:
        pending = pending_return_inspection(history)
        if pending is not None:
            raise TransitionError(
                f"X-ray endorsement was {pending}: the container must go back to "
                "physical inspection and leave it before release"
            )
        if has_open_hold:
            raise TransitionError("container has an open hold (X-ray suspicion)")
        if agency_blocker is not None:
            raise TransitionError(agency_blocker)


def _check_queue_entry(history: list[LoggedEvent], new: LoggedEvent) -> None:
    """A container queues for a scan before the scan, never during or before an earlier one."""
    if XRAY_STAGE in open_stages(history):
        raise TransitionError("container is being scanned; record the end of the scan first")
    if any(e.stage_code == XRAY_STAGE and e.occurred_at > new.occurred_at for e in history):
        raise TransitionError("X-ray queue entry is earlier than the last X-ray scan")


def _check_scan_start(history: list[LoggedEvent], new: LoggedEvent) -> None:
    """Each scan needs its own queue entry, so the wait for the scanner is measured.

    The container is still in the queue, or left it after the previous scan
    began and has not been scanned since.
    """
    queue = [e for e in history if e.stage_code == XRAY_QUEUE_STAGE]
    if XRAY_QUEUE_STAGE not in open_stages(history):
        last_scan = max(
            (
                e.occurred_at
                for e in history
                if e.stage_code == XRAY_STAGE and e.event_type is EventType.ENTER
            ),
            default=None,
        )
        entries = [e.occurred_at for e in queue if e.event_type is EventType.ENTER]
        if not any(last_scan is None or at > last_scan for at in entries):
            raise TransitionError("X-ray scan needs an X-ray queue entry first")
    if any(e.occurred_at > new.occurred_at for e in queue):
        raise TransitionError("X-ray scan is earlier than the last X-ray queue event")


def ends_xray_queue(history: Iterable[LoggedEvent], new: LoggedEvent) -> bool:
    """Whether ``new`` starts the scan of a container that is still in the X-ray queue.

    The queue ends at that moment, so the X-ray unit records one event, not two.
    """
    return (
        new.stage_code == XRAY_STAGE
        and new.event_type is EventType.ENTER
        and XRAY_QUEUE_STAGE in open_stages(history)
    )
