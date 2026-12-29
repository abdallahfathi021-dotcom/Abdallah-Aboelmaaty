"""Load synthetic demo data: shipments, containers and their stage events.

Everything generated here is made up. Owner codes, bills of lading and
vessel names are fictional, and times are random draws, not measurements.

    python -m app.seed_demo --containers 30 --seed 1

``--history-days`` spreads the containers over a longer past (default three
weeks), which gives a realistic share of old, finished visits for
benchmarks.
"""

import argparse
import random
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.container_number import check_digit
from app.db import SessionLocal
from app.models import (
    Agency,
    AgencyDecision,
    AgencyReview,
    ContactRole,
    Container,
    Declaration,
    EventType,
    Hold,
    HoldReason,
    InspectionResult,
    Lane,
    Shipment,
    ShipmentContact,
    Stage,
    StageEvent,
    XrayEndorsement,
)
from app.transitions import XRAY_QUEUE_STAGE

OWNER_CODES = ["ZZZU", "ZZYU", "ZZXU"]  # not real owner codes
VESSELS = ["MV Demo Star", "MV Sample Bay", "MV Test Horizon"]

# Rough (min, max) hours per stage for the demo only.
DEMO_HOURS = {
    "pre_registration": (1, 48),
    "pre_arrival_declaration": (2, 48),
    "vessel_arrival": (2, 12),
    "discharge_and_yard": (4, 36),
    "classification_and_lane": (1, 12),
    "physical_inspection": (2, 24),
    "xray_queue": (0.5, 8),
    "xray_scan": (0.03, 0.15),  # 2 to 9 minutes, so some go over the 5-minute target
    "agency_review": (12, 96),
    "valuation": (2, 24),
    "duty_payment": (1, 12),
    "customs_release": (1, 6),
    "terminal_and_line_clearance": (2, 30),
    "gate_out": (0.25, 2),
}
# Share of each X-ray endorsement in the demo; not measured anywhere.
ENDORSEMENT_WEIGHTS = {
    XrayEndorsement.NO_NOTES: 75,
    XrayEndorsement.DENSITIES: 15,
    XrayEndorsement.SUSPICION: 10,
}
# How often the return inspection finds a violation in the demo; also made up.
DEMO_VIOLATION_CHANCE = {XrayEndorsement.DENSITIES: 0.15, XrayEndorsement.SUSPICION: 0.6}
DEMO_OFFICERS = ["Demo Officer 1", "Demo Officer 2"]  # made-up names
DEMO_COMMITTEE = ["Demo Member A", "Demo Member B", "Demo Member C"]
# How many agencies review a container in the demo, and how likely each number is.
AGENCY_COUNT_WEIGHTS = {1: 60, 2: 30, 3: 10}
LANE_WEIGHTS = {Lane.GREEN: 40, Lane.BLUE: 15, Lane.YELLOW: 20, Lane.RED: 25}


def _container_number(rng: random.Random, taken: set[str]) -> str:
    while True:
        prefix = f"{rng.choice(OWNER_CODES)}{rng.randrange(1_000_000):06d}"
        number = prefix + str(check_digit(prefix))
        if number not in taken:
            taken.add(number)
            return number


def _path_for(lane: Lane, stages: list[Stage], rng: random.Random) -> list[Stage]:
    path = [s for s in stages if lane is Lane.RED or not s.red_lane_only]
    if lane is not Lane.RED and rng.random() < 0.7:
        # Most non-red cargo needs no agency approval in this demo.
        path = [s for s in path if s.code != "agency_review"]
    return path


def seed(
    session: Session,
    containers: int,
    rng: random.Random,
    now: datetime,
    history_days: float = 21,
) -> int:
    stages = list(session.scalars(select(Stage).order_by(Stage.sequence)))
    if not stages:
        raise SystemExit("No stages found. Run 'alembic upgrade head' first.")
    agencies = list(session.scalars(select(Agency).order_by(Agency.id)))

    taken = set(session.scalars(select(Container.number)))
    taken_bills = set(session.scalars(select(Shipment.bill_of_lading)))
    created = 0
    while created < containers:
        serial = rng.randrange(10**8)
        if f"DEMOBL{serial:08d}" in taken_bills:
            continue  # serials are random; large runs draw the same one now and then
        taken_bills.add(f"DEMOBL{serial:08d}")
        lane = rng.choices(list(LANE_WEIGHTS), weights=list(LANE_WEIGHTS.values()))[0]
        shipment = Shipment(
            bill_of_lading=f"DEMOBL{serial:08d}",
            acid=f"DEMOACID{serial:08d}",
            vessel_name=rng.choice(VESSELS),
        )
        shipment.declarations.append(
            Declaration(number=f"DEMODECL{serial:08d}", lane=lane, currency="USD")
        )
        # ".invalid" is reserved and never resolves, so demo data can never
        # email anyone, even with a real mail server configured.
        shipment.contacts = [
            ShipmentContact(role=role, name=f"Demo {role.value} {serial:08d}", email=email)
            for role, email in (
                (ContactRole.BROKER, f"broker{serial:08d}@demo.invalid"),
                (ContactRole.IMPORTER, f"importer{serial:08d}@demo.invalid"),
            )
        ]
        session.add(shipment)

        for _ in range(min(rng.randint(1, 3), containers - created)):
            container = Container(
                number=_container_number(rng, taken),
                size_type=rng.choice(["22G1", "45G1", "45R1"]),
                package_count=rng.randint(10, 900),
                shipment=shipment,
            )
            session.add(container)
            # Start somewhere in the history window; recent ones stop part-way.
            clock = now - timedelta(hours=rng.uniform(24, max(history_days, 1) * 24))
            hold: Hold | None = None
            for stage, outcome in _steps(_path_for(lane, stages, rng), rng):
                low, high = DEMO_HOURS[stage.code]
                duration = timedelta(hours=rng.uniform(low, high))
                if stage.code == "agency_review" and clock < now:
                    session.add_all(
                        _demo_reviews(container, agencies, clock, clock + duration, now)
                    )
                if clock + duration > now:
                    if clock < now:
                        session.add(_event(container, stage, EventType.ENTER, clock))
                    break
                session.add(_event(container, stage, EventType.ENTER, clock))
                if hold is not None and stage.code == "physical_inspection":
                    # Opened in the yard: the movement officer and the
                    # committee lift the hold once the return inspection ends.
                    _close_demo_hold(hold, clock + duration, rng)
                    hold = None
                clock += duration
                exit_event = _event(container, stage, EventType.EXIT, clock, outcome)
                session.add(exit_event)
                if outcome is XrayEndorsement.SUSPICION:
                    hold = _demo_hold(container, stage, exit_event, rng)
                    session.add(hold)
                if stage.code != XRAY_QUEUE_STAGE:  # the scan starts as the queue ends
                    clock += timedelta(hours=rng.uniform(0, 8))  # waiting before the next stage
            created += 1
    session.commit()
    return created


def _steps(path: list[Stage], rng: random.Random) -> Iterator[tuple[Stage, str | None]]:
    """The stages to walk, with the outcome recorded on each exit, if any.

    That is the X-ray endorsement on the scan, and the result of a return
    inspection.

    After densities or suspicion the container goes back to physical
    inspection before carrying on along its path.
    """
    inspection = next((s for s in path if s.code == "physical_inspection"), None)
    for stage in path:
        if stage.code != "xray_scan":
            yield stage, None
            continue
        endorsement = rng.choices(
            list(ENDORSEMENT_WEIGHTS), weights=list(ENDORSEMENT_WEIGHTS.values())
        )[0]
        yield stage, endorsement
        if endorsement.needs_return_inspection and inspection is not None:
            found = rng.random() < DEMO_VIOLATION_CHANCE[endorsement]
            yield (
                inspection,
                InspectionResult.VIOLATION_FOUND if found else InspectionResult.NO_VIOLATION_FOUND,
            )


def _demo_reviews(
    container: Container, agencies: list[Agency], start: datetime, end: datetime, now: datetime
) -> Iterator[AgencyReview]:
    """The agencies reviewing the container in one agency stage visit, in parallel.

    The slowest one decides when the visit ends. Decisions later than ``now``
    have not been made yet. Everything is accepted, so the path can go on.
    """
    # Drawn apart from the paths, so that a seed gives the same paths as before.
    rng = random.Random(container.number)
    count = rng.choices(list(AGENCY_COUNT_WEIGHTS), weights=list(AGENCY_COUNT_WEIGHTS.values()))[0]
    for i, agency in enumerate(rng.sample(agencies, count)):
        sampled_at = start + (end - start) * rng.uniform(0, 0.1)
        decided_at = end if i == 0 else start + (end - start) * rng.uniform(0.2, 1)
        if sampled_at > now:
            continue
        decided = decided_at <= now
        yield AgencyReview(
            container=container,
            agency=agency,
            sampled_at=sampled_at,
            decided_at=decided_at if decided else None,
            decision=AgencyDecision.ACCEPTED if decided else None,
        )


def _demo_hold(container: Container, stage: Stage, event: StageEvent, rng: random.Random) -> Hold:
    serial = rng.randrange(10**6)
    return Hold(
        container=container,
        reason=HoldReason.XRAY_SUSPICION,
        report_number=f"DEMO-RPT-{serial:06d}",
        memo_number=f"DEMO-MEMO-{serial:06d}",
        raised_by_event=event,
        raised_at=event.occurred_at,
        raised_department_id=stage.department_id,
    )


def _close_demo_hold(hold: Hold, at: datetime, rng: random.Random) -> None:
    hold.closed_at = at
    hold.movement_officer = rng.choice(DEMO_OFFICERS)
    hold.committee_members = rng.sample(DEMO_COMMITTEE, 2)
    hold.close_notes = "Synthetic demo case."


def _event(
    container: Container,
    stage: Stage,
    kind: EventType,
    at: datetime,
    outcome: str | None = None,
) -> StageEvent:
    return StageEvent(
        container=container, stage=stage, event_type=kind, occurred_at=at, outcome=outcome
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--containers", type=int, default=30)
    parser.add_argument("--seed", type=int, default=None, help="random seed, for repeatable data")
    parser.add_argument(
        "--history-days", type=float, default=21, help="how far back container paths start"
    )
    args = parser.parse_args()
    with SessionLocal() as session:
        count = seed(
            session,
            args.containers,
            random.Random(args.seed),
            datetime.now(UTC),
            history_days=args.history_days,
        )
    print(f"Created {count} synthetic containers.")


if __name__ == "__main__":
    main()
