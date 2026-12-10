# Container Path Tracking

A platform that lets every port department follow a container from vessel arrival to gate-out, so delays become visible and customs release time goes down.

This is an independent personal project. It is generic, is not connected to any customs or port system, and uses only generated sample data.

## How it works

Every time a container enters or leaves a stage of its path, one **stage event** is recorded with the time it happened. Everything else is derived from that log:

- where the container is now, and since when
- how long it spent in each stage (dwell time), including repeat visits
- how long it waited between stages with nobody working on it
- total elapsed time until gate-out

The 13 stages and the departments that own them come from the study in [`docs/container-path-damietta.md`](docs/container-path-damietta.md). They follow Damietta's order, where physical inspection comes before the X-ray scan. Physical inspection and X-ray apply to red-lane containers only.

## Status

Milestone 1 (backend foundation) is in place: data model, migrations, an API to register containers and record stage transitions, dwell-time calculation, tests and CI. The department dashboard API (which containers are in each department's stages right now) is in place too. Next milestones are tracked as GitHub issues.

## Project layout

```
backend/
  app/
    main.py             FastAPI application
    models.py           SQLAlchemy models (departments, stages, shipments,
                        declarations, containers, stage events)
    transitions.py      rules checked before a stage event is accepted
    dwell.py            dwell and waiting time calculation
    boards.py           department dashboards: open visits and daily counts
    container_number.py ISO 6346 container number validation
    seed_demo.py        synthetic demo data loader
    api/                HTTP endpoints
  migrations/           Alembic migrations (schema and reference stages)
  tests/                pytest suite, runs against PostgreSQL
docs/                   background study
```

## Development setup

Requirements: Python 3.12+, and PostgreSQL 16 (Docker is the easiest way).

```bash
# 1. Start PostgreSQL (creates the "tracking" and "tracking_test" databases)
docker compose up -d db

# 2. Install the backend
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env

# 3. Create the schema and the reference stages
alembic upgrade head

# 4. Optional: load synthetic demo containers
python -m app.seed_demo --containers 30 --seed 1

# 5. Run the API
uvicorn app.main:app --reload
```

The interactive API docs are then at http://localhost:8000/docs.

### Tests and lint

```bash
cd backend
pytest
ruff check . && ruff format --check .
```

The tests use the `tracking_test` database (override with `TEST_DATABASE_URL`). They build the schema by running the migrations, so the migrations are tested too, and each test is rolled back.

CI runs the same steps on every pull request, see [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

## API overview

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness check |
| GET | `/departments`, `/stages` | Reference data: departments and the 13 stages in order |
| POST, GET | `/shipments`, `/shipments/{id}` | Register a shipment (bill of lading, ACID, vessel) |
| POST, GET | `/shipments/{id}/declarations` | Lodge a customs declaration |
| PATCH | `/declarations/{id}/lane` | Record the risk lane: green, blue, yellow or red |
| POST, GET | `/containers`, `/containers/{number}` | Register a container (ISO 6346 number) |
| POST, GET | `/containers/{number}/events` | Record or list stage enter/exit events |
| GET | `/containers/{number}/timeline` | Current stage, dwell per stage, waiting and elapsed time |
| GET | `/departments/{code}/containers` | Department dashboard: containers in its stages now, oldest first, and counts per stage |

Example: record that a container entered X-ray scanning.

```bash
curl -X POST localhost:8000/containers/ZZZU0000010/events \
  -H 'Content-Type: application/json' \
  -d '{"stage_code": "xray_scan", "event_type": "enter", "occurred_at": "2026-03-01T10:00:00+02:00"}'
```

### Department dashboard

`GET /departments/{code}/containers` answers "what is waiting on us right now?" for one department. For example, `customs_inspection` sees the red-lane containers in physical inspection, and `customs_xray` sees those that have moved on to the X-ray scan after inspection.

- `containers`: the open stage visits, longest wait first, with lane, entry time, dwell so far, and `over_target` (`null` until the stage has a target time).
- `stages`: per stage, how many containers are in it now, and how many entered and left during `day`.
- Query parameters: `lane`, `shipment_id` (both also narrow the counts), `day` (`YYYY-MM-DD`, defaults to today at the port) and `limit`.

"Today" follows the port's time zone, set with `PORT_TIMEZONE` (default `Africa/Cairo`). Counts are of events, so a container that enters the same stage twice in a day counts twice.

```bash
curl 'localhost:8000/departments/customs_inspection/containers?lane=red'
```

An event is refused with `409 Conflict` if it would make the path inconsistent: entering a stage the container is already in, leaving one it is not in, going back in time within a stage, X-ray for a non-red-lane container, or anything after gate-out.

## Data

All data in this repository, including the tests and the demo loader, is synthetic. Container owner codes such as `ZZZU` are made up, and no real shipments, people or customs records are used.
