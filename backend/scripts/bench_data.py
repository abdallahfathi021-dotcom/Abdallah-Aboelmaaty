"""Synthetic data shared by the benchmarks. Never point them at a real database."""

import argparse
import os
import random
import statistics
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


def parser(description: str) -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=description)
    result.add_argument("--containers", type=int, default=50_000)
    result.add_argument("--history-days", type=float, default=180)
    result.add_argument("--runs", type=int, default=5, help="timed runs of each request")
    result.add_argument("--seed", type=int, default=1)
    return result


def prepare(containers: int, history_days: float, seed_number: int) -> None:
    """Migrate the database in ``DATABASE_URL`` and fill it up to ``containers``."""
    if "DATABASE_URL" not in os.environ:
        raise SystemExit("Set DATABASE_URL to a database used only for benchmarks.")

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import func, select, text

    from app.db import SessionLocal
    from app.models import Container, StageEvent
    from app.seed_demo import seed

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", os.environ["DATABASE_URL"])
    command.upgrade(config, "head")

    with SessionLocal() as session:
        missing = containers - session.scalar(select(func.count(Container.id)))
        if missing > 0:
            print(f"Seeding {missing} synthetic containers...", flush=True)
            rng = random.Random(seed_number)
            now = datetime.now(UTC)
            while missing > 0:
                batch = min(missing, 2_000)
                seed(session, batch, rng, now, history_days=history_days)
                missing -= batch
            session.execute(text("ANALYZE"))
            session.commit()
        total = session.scalar(select(func.count(Container.id)))
        events = session.scalar(select(func.count(StageEvent.id)))
    print(f"{total} containers, {events} stage events")


def median_ms(request: Callable[[], object], runs: int) -> float:
    """Median time of ``runs`` calls, after one that warms the caches."""
    request()
    timings = []
    for _ in range(runs):
        start = time.perf_counter()
        request()
        timings.append(time.perf_counter() - start)
    return statistics.median(timings) * 1000
