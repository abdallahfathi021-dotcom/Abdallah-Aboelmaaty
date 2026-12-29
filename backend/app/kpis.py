"""Release-time KPIs, computed from the stage event log.

The measures follow the WCO Time Release Study (TRS) idea of fixed
measurement points: every time is the difference between two recorded
events, and the report gives the median and the 90th percentile, so a few
very slow containers do not hide what usually happens.

Measurement points, using the stages of the Damietta study:

* **total release time**: first entry into ``discharge_and_yard`` to the exit
  from ``gate_out``. Counted in the period the container gated out.
* **customs release time**: the declaration was lodged (the earliest
  ``lodged_at`` of the shipment's declarations, or else the first entry into
  ``pre_arrival_declaration``) to the exit from ``customs_release``, when the
  permit is issued. Counted in the period the permit was issued.
* **post-release time**: exit from ``customs_release`` to exit from
  ``gate_out``. Counted in the period the container gated out.
* **agency time**: each regulatory agency's review of a container, from its
  sample to its decision, counted in the period of the decision. Agencies
  work in parallel, so their times overlap and do not add up.
* **waiting time**: inside the total release window, the time the container
  was in no stage at all. Counted with the total release time.
* **X-ray hit rate**: of the return inspections that ended in the period with a
  result, the share that found a violation. Separately per endorsement:
  ``suspicion`` is the hit rate proper, ``densities`` only says the image was
  unclear. Returns without a result (from before it was required) are counted
  apart and are not misses.
* **stage and department time**: each finished stage visit, from entry to
  exit, counted in the period the visit ended. Repeat visits count as
  separate visits.

Percentiles use linear interpolation between the closest ranks, the same
as PostgreSQL's ``percentile_cont`` and the default of most spreadsheets.

Everything here is pure, so it can be tested without a database. It is the
definition of the measures; the API computes the same report in SQL
(``app.kpi_queries``), which the tests compare with this one.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.dwell import StageVisit, build_visits, covered
from app.models import InspectionResult, Lane, XrayEndorsement
from app.transitions import FINAL_STAGE, LoggedEvent, finished_returns, inspection_result

DISCHARGE_STAGE = "discharge_and_yard"
DECLARATION_STAGE = "pre_arrival_declaration"
RELEASE_STAGE = "customs_release"


def percentile(sorted_values: Sequence[float], q: float) -> float:
    """The q-th quantile (0 to 1) of already sorted values, linear interpolation."""
    if not sorted_values:
        raise ValueError("no values")
    if not 0 <= q <= 1:
        raise ValueError("q must be between 0 and 1")
    position = (len(sorted_values) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    fraction = position - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * fraction


@dataclass(frozen=True)
class Summary:
    """Median and 90th percentile of a set of durations."""

    count: int
    median: timedelta | None
    p90: timedelta | None

    @classmethod
    def of(cls, durations: Iterable[timedelta]) -> "Summary":
        seconds = sorted(d.total_seconds() for d in durations)
        if not seconds:
            return cls(0, None, None)
        return cls(
            len(seconds),
            timedelta(seconds=percentile(seconds, 0.5)),
            timedelta(seconds=percentile(seconds, 0.9)),
        )


@dataclass(frozen=True)
class ContainerHistory:
    """What the report needs to know about one container."""

    container_id: int
    lane: Lane | None
    declaration_lodged_at: datetime | None
    events: Sequence[LoggedEvent]


@dataclass(frozen=True)
class Milestones:
    """The measurement points of one container, when they have happened."""

    lodged_at: datetime | None
    discharged_at: datetime | None
    released_at: datetime | None
    gated_out_at: datetime | None
    visits: list[StageVisit]

    @classmethod
    def of(cls, history: ContainerHistory) -> "Milestones":
        visits = build_visits(history.events)

        def first_entry(stage: str) -> datetime | None:
            return next((v.entered_at for v in visits if v.stage_code == stage), None)

        def last_exit(stage: str) -> datetime | None:
            exits = [v.exited_at for v in visits if v.stage_code == stage and v.exited_at]
            return max(exits, default=None)

        return cls(
            lodged_at=history.declaration_lodged_at or first_entry(DECLARATION_STAGE),
            discharged_at=first_entry(DISCHARGE_STAGE),
            released_at=last_exit(RELEASE_STAGE),
            gated_out_at=last_exit(FINAL_STAGE),
            visits=visits,
        )

    def waiting(self) -> timedelta | None:
        """Time inside the release window with the container in no stage."""
        if self.discharged_at is None or self.gated_out_at is None:
            return None
        start, end = self.discharged_at, self.gated_out_at
        clipped = [
            (max(v.entered_at, start), min(v.exited_at or end, end))
            for v in self.visits
            if v.entered_at < end and (v.exited_at or end) > start
        ]
        return max(end - start - covered(clipped), timedelta())


def _span(start: datetime | None, end: datetime | None) -> timedelta | None:
    if start is None or end is None or end < start:
        return None
    return end - start


@dataclass(frozen=True)
class LaneKpi:
    lane: Lane | None
    containers: int
    share: float
    total_release: Summary


@dataclass(frozen=True)
class OverTarget:
    container_id: int
    stage_code: str
    entered_at: datetime
    dwell: timedelta


@dataclass
class Report:
    total_release: Summary
    customs_release: Summary
    post_release: Summary
    waiting: Summary
    stages: dict[str, Summary]
    departments: dict[str, Summary]
    lanes: list[LaneKpi]


LANE_ORDER = [Lane.GREEN, Lane.BLUE, Lane.YELLOW, Lane.RED, None]


def build_report(
    histories: Iterable[ContainerHistory],
    *,
    start: datetime,
    end: datetime,
    stage_departments: dict[str, str],
) -> Report:
    """KPIs for events in ``[start, end)``.

    ``stage_departments`` maps every stage code to its department code, in
    stage order; the stage and department lists keep that order.
    """

    def in_period(moment: datetime | None) -> bool:
        return moment is not None and start <= moment < end

    total: list[timedelta] = []
    customs: list[timedelta] = []
    post: list[timedelta] = []
    waiting: list[timedelta] = []
    by_stage: dict[str, list[timedelta]] = {code: [] for code in stage_departments}
    by_department: dict[str, list[timedelta]] = {d: [] for d in stage_departments.values()}
    by_lane: dict[Lane | None, list[timedelta]] = {}
    # Containers that gated out without a discharge event still count in the
    # lane share; they only have no release time.
    lane_containers: dict[Lane | None, int] = {}

    for history in histories:
        m = Milestones.of(history)

        if in_period(m.gated_out_at):
            release = _span(m.discharged_at, m.gated_out_at)
            lane_containers[history.lane] = lane_containers.get(history.lane, 0) + 1
            by_lane.setdefault(history.lane, [])
            if release is not None:
                total.append(release)
                by_lane[history.lane].append(release)
                waited = m.waiting()
                if waited is not None:
                    waiting.append(waited)
            if (after := _span(m.released_at, m.gated_out_at)) is not None:
                post.append(after)

        if in_period(m.released_at) and (span := _span(m.lodged_at, m.released_at)) is not None:
            customs.append(span)

        for visit in m.visits:
            if visit.exited_at is None or not in_period(visit.exited_at):
                continue
            dwell = visit.exited_at - visit.entered_at
            by_stage.setdefault(visit.stage_code, []).append(dwell)
            department = stage_departments.get(visit.stage_code)
            if department is not None:
                by_department[department].append(dwell)

    gated_out = sum(lane_containers.values())
    lanes = [
        LaneKpi(
            lane,
            lane_containers[lane],
            lane_containers[lane] / gated_out,
            Summary.of(by_lane[lane]),
        )
        for lane in LANE_ORDER
        if lane in lane_containers
    ]

    return Report(
        total_release=Summary.of(total),
        customs_release=Summary.of(customs),
        post_release=Summary.of(post),
        waiting=Summary.of(waiting),
        stages={code: Summary.of(values) for code, values in by_stage.items()},
        departments={code: Summary.of(values) for code, values in by_department.items()},
        lanes=lanes,
    )


@dataclass(frozen=True)
class ReviewSpan:
    """One regulatory agency's review of a container."""

    agency_code: str
    sampled_at: datetime
    decided_at: datetime | None


def agency_times(
    reviews: Iterable[ReviewSpan], *, start: datetime, end: datetime, agencies: Sequence[str]
) -> dict[str, Summary]:
    """Per agency code, the time from sample to decision for decisions in ``[start, end)``."""
    durations: dict[str, list[timedelta]] = {code: [] for code in agencies}
    for review in reviews:
        if review.decided_at is not None and start <= review.decided_at < end:
            durations[review.agency_code].append(review.decided_at - review.sampled_at)
    return {code: Summary.of(values) for code, values in durations.items()}


# Endorsements that send a container back to inspection, in report order.
RETURN_ENDORSEMENTS = [XrayEndorsement.SUSPICION, XrayEndorsement.DENSITIES]


@dataclass(frozen=True)
class XrayHits:
    """Finished return inspections after one kind of X-ray endorsement."""

    violations: int = 0
    no_violations: int = 0
    without_result: int = 0

    @property
    def checked(self) -> int:
        return self.violations + self.no_violations

    @property
    def rate(self) -> float | None:
        return self.violations / self.checked if self.checked else None


def xray_hits(
    histories: Iterable[Iterable[LoggedEvent]], *, start: datetime, end: datetime
) -> dict[XrayEndorsement, XrayHits]:
    """Per endorsement, what the return inspections that ended in ``[start, end)`` found."""
    counts = {
        endorsement: dict.fromkeys([*InspectionResult, None], 0)
        for endorsement in RETURN_ENDORSEMENTS
    }
    for events in histories:
        for endorsement, leave in finished_returns(events):
            if start <= leave.occurred_at < end:
                counts[endorsement][inspection_result(leave.outcome)] += 1
    return {
        endorsement: XrayHits(
            by_result[InspectionResult.VIOLATION_FOUND],
            by_result[InspectionResult.NO_VIOLATION_FOUND],
            by_result[None],
        )
        for endorsement, by_result in counts.items()
    }


def over_target_now(
    histories: Iterable[tuple[int, Iterable[LoggedEvent]]],
    target_minutes: dict[str, int],
    now: datetime,
) -> list[OverTarget]:
    """Open stage visits that have been longer than their stage's target, longest first."""
    result = [
        OverTarget(container_id, v.stage_code, v.entered_at, v.dwell(now))
        for container_id, events in histories
        for v in build_visits(events)
        if v.is_open
        and v.stage_code in target_minutes
        and v.dwell(now) > timedelta(minutes=target_minutes[v.stage_code])
    ]
    return sorted(result, key=lambda o: (o.entered_at, o.container_id))
