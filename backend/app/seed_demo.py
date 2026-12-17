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
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.container_number import check_digit
from app.db import SessionLocal
from app.models import (
    Container,
    Declaration,
    EventType,
    Lane,
    Shipment,
    Stage,
    StageEvent,
    XrayEndorsement,
)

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
    "xray_scan": (1, 8),
    "agency_review": (12, 96),
    "valuation": (2, 24),
    "duty_payment": (1, 12),
    "customs_release": (1, 6),
    "terminal_and_line_clearance": (2, 30),
    "gate_out": (0.25, 2),
}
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
            for stage in _path_for(lane, stages, rng):
                low, high = DEMO_HOURS[stage.code]
                duration = timedelta(hours=rng.uniform(low, high))
                if clock + duration > now:
                    if clock < now:
                        session.add(_event(container, stage, EventType.ENTER, clock))
                    break
                session.add(_event(container, stage, EventType.ENTER, clock))
                clock += duration
                outcome = XrayEndorsement.NO_NOTES if stage.code == "xray_scan" else None
                session.add(_event(container, stage, EventType.EXIT, clock, outcome))
                clock += timedelta(hours=rng.uniform(0, 8))  # waiting before the next stage
            created += 1
    session.commit()
    return created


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
