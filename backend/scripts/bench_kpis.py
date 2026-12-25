"""Time the release-time KPI report on a large synthetic data set.

All data is made up by ``app.seed_demo``. Run it against a database of its
own, never a real one: it migrates the database and adds containers to it.

    DATABASE_URL=postgresql+psycopg://tracking:tracking@localhost:5432/tracking_bench \\
        python scripts/bench_kpis.py --containers 50000 --history-days 365

The data is only seeded when the database has fewer containers than asked
for, so a second run measures the same data again.
"""

from datetime import UTC, datetime, timedelta

from bench_data import median_ms, parser, prepare

PERIOD_DAYS = [7, 30, 90, 366]


def main() -> None:
    args = parser(__doc__.splitlines()[0]).parse_args()
    prepare(args.containers, args.history_days, args.seed)

    from app.api.kpis import build_kpi_report
    from app.db import SessionLocal
    from app.models import Lane

    end = datetime.now(UTC).date()
    for days in PERIOD_DAYS:
        for lane in (None, Lane.RED):

            def report(days: int = days, lane: Lane | None = lane):
                # A session of its own, like a request, so nothing is cached in it.
                with SessionLocal() as session:
                    return build_kpi_report(session, end - timedelta(days=days - 1), end, lane)

            gated_out = report().total_release.count
            print(
                f"{days:4} days, {lane or 'all lanes':9} {median_ms(report, args.runs):8.1f} ms"
                f"  ({gated_out} containers gated out)"
            )


if __name__ == "__main__":
    main()
