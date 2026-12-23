"""Release-time KPIs, computed without a database."""

from datetime import UTC, datetime, timedelta

import pytest

from app.kpis import (
    ContainerHistory,
    Milestones,
    Summary,
    build_report,
    over_target_now,
    percentile,
)
from app.models import EventType, Lane
from app.transitions import LoggedEvent

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
START = T0
END = T0 + timedelta(days=7)

STAGES = {
    "pre_arrival_declaration": "customs_pre_arrival",
    "discharge_and_yard": "terminal_operator",
    "physical_inspection": "customs_inspection",
    "xray_scan": "customs_xray",
    "valuation": "customs_valuation",
    "duty_payment": "customs_accounts",
    "customs_release": "customs_release",
    "gate_out": "customs_gate",
}


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def visit(stage: str, enter: float, exit: float | None = None) -> list[LoggedEvent]:
    events = [LoggedEvent(stage, EventType.ENTER, at(enter))]
    if exit is not None:
        events.append(LoggedEvent(stage, EventType.EXIT, at(exit)))
    return events


def history(cid: int, *visits, lane=Lane.RED, lodged: float | None = None) -> ContainerHistory:
    events = [e for v in visits for e in v]
    lodged_at = at(lodged) if lodged is not None else None
    return ContainerHistory(cid, lane, lodged_at, events)


def red_path(cid: int, offset: float = 0, inspection_hours: float = 4) -> ContainerHistory:
    """A synthetic red-lane container: inspection first, then X-ray (Damietta's order)."""
    o = offset
    i = inspection_hours
    return history(
        cid,
        visit("discharge_and_yard", o + 0, o + 10),
        visit("physical_inspection", o + 12, o + 12 + i),
        visit("xray_scan", o + 13 + i, o + 14 + i),
        visit("customs_release", o + 20, o + 22),
        visit("gate_out", o + 30, o + 31),
        lodged=o - 48,
    )


def hours(delta: timedelta | None) -> float | None:
    return None if delta is None else delta.total_seconds() / 3600


def test_percentile_interpolates_between_ranks():
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    assert percentile(values, 0.5) == 5.5
    assert percentile(values, 0.9) == pytest.approx(9.1)
    assert percentile([7.0], 0.9) == 7.0
    with pytest.raises(ValueError):
        percentile([], 0.5)


def test_summary_of_nothing_is_empty():
    assert Summary.of([]) == Summary(0, None, None)


def test_milestones_of_a_red_lane_container():
    m = Milestones.of(red_path(1))
    assert m.lodged_at == at(-48)
    assert m.discharged_at == at(0)
    assert m.released_at == at(22)
    assert m.gated_out_at == at(31)


def test_declaration_stage_is_used_when_no_lodged_time_is_known():
    h = history(1, visit("pre_arrival_declaration", -30, -29), visit("customs_release", 1, 2))
    assert Milestones.of(h).lodged_at == at(-30)


def test_waiting_counts_only_gaps_inside_the_release_window():
    # Yard 0-10, inspection 12-16, X-ray 17-18, release 20-22, gate 30-31.
    # Gaps: 10-12, 16-17, 18-20, 22-30 = 2 + 1 + 2 + 8 = 13 hours.
    assert hours(Milestones.of(red_path(1)).waiting()) == 13


def test_waiting_is_none_until_the_container_gates_out():
    h = history(1, visit("discharge_and_yard", 0, 10))
    assert Milestones.of(h).waiting() is None


def test_release_times_of_one_container():
    report = build_report([red_path(1)], start=START, end=END, stage_departments=STAGES)
    assert hours(report.total_release.median) == 31
    assert hours(report.customs_release.median) == 22 + 48
    assert hours(report.post_release.median) == 9
    assert hours(report.waiting.median) == 13
    assert report.total_release.count == 1


def test_inspection_and_xray_are_reported_separately():
    histories = [red_path(1, inspection_hours=2), red_path(2, offset=1, inspection_hours=6)]
    report = build_report(histories, start=START, end=END, stage_departments=STAGES)

    inspection = report.stages["physical_inspection"]
    assert inspection.count == 2
    assert hours(inspection.median) == 4
    assert hours(report.stages["xray_scan"].median) == 1
    assert hours(report.departments["customs_inspection"].median) == 4
    assert hours(report.departments["customs_xray"].median) == 1
    # Stages nobody went through are listed with no values.
    assert report.stages["valuation"] == Summary(0, None, None)


def test_median_and_p90_over_many_containers():
    # Total release 31h + k for k = 0..9.
    histories = [red_path(k, offset=k) for k in range(10)]
    for k, h in enumerate(histories):
        # Stretch the gate-out visit by k hours so the totals differ.
        events = [e for e in h.events if e.stage_code != "gate_out"]
        events += visit("gate_out", k + 30, k + 31 + k)
        histories[k] = ContainerHistory(h.container_id, h.lane, h.declaration_lodged_at, events)

    report = build_report(histories, start=START, end=END, stage_departments=STAGES)
    assert report.total_release.count == 10
    assert hours(report.total_release.median) == 35.5
    assert hours(report.total_release.p90) == pytest.approx(39.1)


def test_only_events_inside_the_period_count():
    inside = red_path(1)
    gated_out_after = red_path(2, offset=24 * 7 - 25)  # gate-out after END
    report = build_report([inside, gated_out_after], start=START, end=END, stage_departments=STAGES)
    assert report.total_release.count == 1
    # Its release permit (offset + 22) is still inside the period.
    assert report.customs_release.count == 2
    # A container discharged before the period but gated out inside it counts.
    early = red_path(3, offset=-5)
    report = build_report([early], start=START, end=END, stage_departments=STAGES)
    assert report.total_release.count == 1
    assert report.stages["discharge_and_yard"].count == 1  # exited at +5h


def test_open_visits_are_not_measured():
    h = history(1, visit("discharge_and_yard", 0, 10), visit("physical_inspection", 12))
    report = build_report([h], start=START, end=END, stage_departments=STAGES)
    assert report.stages["physical_inspection"].count == 0
    assert report.total_release.count == 0
    assert report.lanes == []


def test_lane_share_and_release_time_per_lane():
    green = history(
        10,
        visit("discharge_and_yard", 0, 5),
        visit("customs_release", 6, 7),
        visit("gate_out", 8, 9),
        lane=Lane.GREEN,
    )
    unassigned = history(11, visit("gate_out", 8, 9), lane=None)
    histories = [red_path(1), red_path(2), green, unassigned]
    report = build_report(histories, start=START, end=END, stage_departments=STAGES)

    lanes = {k.lane: k for k in report.lanes}
    assert [k.lane for k in report.lanes] == [Lane.GREEN, Lane.RED, None]
    assert lanes[Lane.RED].containers == 2
    assert lanes[Lane.RED].share == 0.5
    assert hours(lanes[Lane.GREEN].total_release.median) == 9
    # No discharge event: counted in the share, but has no release time.
    assert lanes[None].containers == 1
    assert lanes[None].total_release.count == 0
    assert report.total_release.count == 3


def test_over_target_now_lists_open_visits_past_their_target():
    now = at(10)
    histories = [
        (1, visit("physical_inspection", 0)),  # 10h, target 6: over
        (2, visit("physical_inspection", 5)),  # 5h: not yet
        (3, visit("physical_inspection", 0, 9)),  # left: not counted
        (4, visit("valuation", 0)),  # no target
        (5, visit("xray_scan", 2)),  # 8h, target 4: over
    ]
    result = over_target_now(histories, {"physical_inspection": 360, "xray_scan": 240}, now)
    assert [(o.container_id, o.stage_code) for o in result] == [
        (1, "physical_inspection"),
        (5, "xray_scan"),
    ]
    assert hours(result[0].dwell) == 10
