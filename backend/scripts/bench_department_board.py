"""Time the department board endpoint on a large synthetic data set.

All data is made up by ``app.seed_demo``. Run it against a database of its
own, never a real one: it migrates the database and adds containers to it.

    DATABASE_URL=postgresql+psycopg://tracking:tracking@localhost:5432/tracking_bench \\
        python scripts/bench_department_board.py --containers 50000 --history-days 180

The data is only seeded when the database has fewer containers than asked
for, so a second run measures the same data again.
"""

import argparse
import os
import random
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

DEPARTMENTS = [
    "customs_inspection",
    "customs_xray",
    "customs_valuation",
    "regulatory_agencies",
    "terminal_operator",
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--containers", type=int, default=50_000)
    parser.add_argument("--history-days", type=float, default=180)
    parser.add_argument("--runs", type=int, default=5, help="timed requests per department")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    if "DATABASE_URL" not in os.environ:
        raise SystemExit("Set DATABASE_URL to a database used only for benchmarks.")

    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select, text

    from app.db import SessionLocal
    from app.main import create_app
    from app.models import Container, Department, StageEvent
    from app.seed_demo import seed

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", os.environ["DATABASE_URL"])
    command.upgrade(config, "head")

    with SessionLocal() as session:
        existing = session.scalar(select(func.count(Container.id)))
        missing = args.containers - existing
        if missing > 0:
            print(f"Seeding {missing} synthetic containers...", flush=True)
            rng = random.Random(args.seed)
            now = datetime.now(UTC)
            while missing > 0:
                batch = min(missing, 2_000)
                seed(session, batch, rng, now, history_days=args.history_days)
                missing -= batch
            session.execute(text("ANALYZE"))
            session.commit()
        containers = session.scalar(select(func.count(Container.id)))
        events = session.scalar(select(func.count(StageEvent.id)))
        codes = set(session.scalars(select(Department.code)))
    print(f"{containers} containers, {events} stage events")

    client = TestClient(create_app())
    for code in DEPARTMENTS:
        if code not in codes:
            continue
        timings = []
        for _ in range(args.runs + 1):
            start = time.perf_counter()
            response = client.get(f"/departments/{code}/containers")
            timings.append(time.perf_counter() - start)
            response.raise_for_status()
        body = response.json()
        # The first request warms caches and is left out.
        median_ms = statistics.median(timings[1:]) * 1000
        print(f"{code:24} {median_ms:8.1f} ms  ({body['total_containers']} open)")


if __name__ == "__main__":
    main()
