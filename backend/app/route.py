"""Where a container came from and where it is expected to go next.

Shown to every department next to its own stage. The stage before is a fact
from the event log. The stage after is only what the port's order suggests:
at Damietta physical inspection, then the X-ray queue, then the scan, and back
to inspection after densities or a suspicion. Nothing is enforced here; what
may be recorded is decided in ``app.transitions``.
"""

from collections.abc import Iterable, Sequence
from typing import Protocol

from app.dwell import StageVisit
from app.models import Lane
from app.transitions import (
    INSPECTION_STAGE,
    XRAY_QUEUE_STAGE,
    XRAY_STAGE,
    LoggedEvent,
    pending_return_inspection,
)

# In the study only red-lane containers go to the regulatory agencies as a rule.
AGENCY_STAGE = "agency_review"


class StageInfo(Protocol):
    code: str
    sequence: int
    red_lane_only: bool


def came_from(visits: Iterable[StageVisit], visit: StageVisit) -> StageVisit | None:
    """The last visit that had ended when ``visit`` began."""
    ended = [
        v
        for v in visits
        if v is not visit and v.exited_at is not None and v.exited_at <= visit.entered_at
    ]
    return max(ended, key=lambda v: (v.exited_at, v.entered_at), default=None)


def expected_next(
    events: Sequence[LoggedEvent],
    visits: Sequence[StageVisit],
    stages: Iterable[StageInfo],
    lane: Lane | None,
    stage_code: str,
) -> str | None:
    """The stage expected after ``stage_code``: the next in order not visited yet.

    None at the end of the path, and while the next step depends on a lane
    that has not been assigned.
    """
    in_queue = any(v.stage_code == XRAY_QUEUE_STAGE and v.is_open for v in visits)
    if stage_code == XRAY_QUEUE_STAGE and in_queue:
        return XRAY_STAGE  # a repeat scan too
    if stage_code != INSPECTION_STAGE and pending_return_inspection(events) is not None:
        return INSPECTION_STAGE

    visited = {v.stage_code for v in visits}
    ordered = sorted(stages, key=lambda s: s.sequence)
    here = next(s.sequence for s in ordered if s.code == stage_code)
    for stage in ordered:
        if stage.sequence <= here or stage.code in visited:
            continue
        if stage.red_lane_only or stage.code == AGENCY_STAGE:
            if lane is None:
                return None
            if lane is not Lane.RED:
                continue
        if stage.code == XRAY_STAGE:
            return XRAY_QUEUE_STAGE  # left the queue without a scan: it queues again
        return stage.code
    return None
