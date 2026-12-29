"""Time the department board endpoint on a large synthetic data set.

All data is made up by ``app.seed_demo``. Run it against a database of its
own, never a real one: it migrates the database and adds containers to it.

    DATABASE_URL=postgresql+psycopg://tracking:tracking@localhost:5432/tracking_bench \\
        python scripts/bench_department_board.py --containers 50000 --history-days 180

The data is only seeded when the database has fewer containers than asked
for, so a second run measures the same data again.
"""

from bench_data import median_ms, parser, prepare

DEPARTMENTS = [
    "customs_inspection",
    "customs_xray",
    "customs_valuation",
    "regulatory_agencies",
    "terminal_operator",
]


def main() -> None:
    args = parser(__doc__.splitlines()[0]).parse_args()
    prepare(args.containers, args.history_days, args.seed)

    from fastapi.testclient import TestClient

    from app.api.deps import get_current_user
    from app.main import create_app

    app = create_app()
    # The board needs a login; the benchmark database has no users.
    app.dependency_overrides[get_current_user] = lambda: None
    client = TestClient(app)
    for code in DEPARTMENTS:

        def board(code: str = code) -> dict:
            response = client.get(f"/departments/{code}/containers")
            response.raise_for_status()
            return response.json()

        open_now = board()["total_containers"]
        print(f"{code:24} {median_ms(board, args.runs):8.1f} ms  ({open_now} open)")


if __name__ == "__main__":
    main()
