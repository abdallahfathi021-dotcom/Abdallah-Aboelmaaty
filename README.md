# Container Path Tracking

A platform that lets every port department follow a container from vessel arrival to gate-out, so delays become visible and customs release time goes down.

This is an independent personal project. It is generic, is not connected to any customs or port system, and uses only generated sample data.

## How it works

Every time a container enters or leaves a stage of its path, one **stage event** is recorded with the time it happened. Everything else is derived from that log, which is the only source of truth:

- where the container is now, and since when
- how long it spent in each stage (dwell time), including repeat visits
- how long it waited between stages with nobody working on it
- total elapsed time until gate-out

The stages and the departments that own them come from the study in [`docs/container-path-damietta.md`](docs/container-path-damietta.md): its 13 steps, with the X-ray step split into the queue for the scanner and the scan itself, which makes 14 stages. They follow Damietta's order: physical inspection, then the X-ray queue, then the scan. Physical inspection and X-ray apply to red-lane containers only.

## Status

Milestone 1 (backend foundation) is in place: data model, migrations, an API to register containers and record stage transitions, dwell-time calculation, tests and CI. The department dashboard API (which containers are in each department's stages right now), delay alerts (over a stage's target time, or close to the end of free storage) shown on the department board and emailed to the department that owns the delay, the release-time KPI report and a React frontend (container timeline and department views, in Arabic and English) are in place too, and so are logins with department roles: everyone signs in, sees the whole path, and records events only for their own department's stages. Next milestones are tracked as GitHub issues.

## Project layout

```
backend/
  app/
    main.py             FastAPI application
    models.py           SQLAlchemy models (departments, stages, shipments,
                        declarations, containers, stage events)
    transitions.py      rules checked before a stage event is accepted
    dwell.py            dwell and waiting time calculation
    route.py            where a container came from and is expected next
    boards.py           department dashboards: open visits and daily counts
    open_visits.py      checks the table of open visits against the event log
                        (python -m app.open_visits)
    holds.py            holds on release (X-ray suspicion): opening and closing
    agency_reviews.py   regulatory agencies: sample, decision, effect on release
    alerts.py           when a delay alert is due, opened and closed
    alert_job.py        periodic alert check (python -m app.alert_job), logged
                        in alert_checks; also deletes old logins
    notify.py           emails new alerts, at most once each
    mailer.py           SMTP connection and failure types
    kpis.py             release-time KPIs: what each measure means, in Python
    kpi_queries.py      the same KPIs computed in SQL, used by the API
    container_number.py ISO 6346 container number validation
    auth.py             password hashing and login tokens
    login_limits.py     locks a username or address after repeated failures
    users.py            creating and changing user accounts (audited)
    audit.py            audit log of changes to reference data
    create_user.py      create a user from the command line
    seed_demo.py        synthetic demo data loader
    api/                HTTP endpoints
  migrations/           Alembic migrations (schema and reference stages)
  scripts/              benchmarks of the department board and KPI report on
                        synthetic data
  tests/                pytest suite, runs against PostgreSQL
frontend/               React + TypeScript web app (Vite)
  src/pages/            login, container search, timeline, department views,
                        release times
  src/auth/             who is signed in
  src/i18n/             Arabic and English text, right-to-left switch
  nginx.conf            web server in production: the built app, and /api
docs/                   background study
scripts/                check of a running deployment
docker-compose.yml      PostgreSQL for development
docker-compose.prod.yml the whole platform, see "Production"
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

# 4. Create the first admin (asks for a password, at least 10 characters)
python -m app.create_user admin1 --role admin

# 5. Optional: load synthetic demo containers
python -m app.seed_demo --containers 30 --seed 1
#    (--history-days 180 spreads them over six months instead of three weeks)

# 6. Run the API
uvicorn app.main:app --reload
```

The interactive API docs are then at http://localhost:8000/docs.

### Downgrading the database

`alembic downgrade <revision>` also works on a database with data in it, but **it deletes data, and upgrading again does not bring it back**. Take a backup first (`pg_dump`) if the data matters.

- Downgrading past the migration that added a table or column deletes what is in it: past `0014` the log of failed logins, past `0013` the agency reviews, past `0010` the email deliveries, past `0009` the contacts, past `0008` the log of alert checks, past `0007` the holds, past `0005` the users, logins and audit log, and past `0004` the alerts.
- Downgrading past `0015` removes the table of open visits. Nothing is lost: upgrading fills it again from the event log.
- Downgrading past `0012` joins the X-ray queue and scan into one visit again, and past `0011` rounds targets up to whole hours.
- Downgrading past `0002` removes the reference stages, and with them **every stage event**. Containers, shipments and declarations stay until `alembic downgrade base`, which removes everything.

### Frontend

Requirements: Node.js 22.12 or newer. With the API running on port 8000:

```bash
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173. The dev server forwards `/api/...` to the backend, so the backend needs no CORS setup; point it elsewhere with `API_URL=http://host:port npm run dev`.

- **Signing in**: every page asks for a login first, with the accounts from [Logins and roles](#logins-and-roles) (step 4 above creates the first admin), then opens the page that was asked for. The login lasts for the browser tab: it survives a reload, and is forgotten when the tab is closed, on **Sign out**, or when the server ends it, which brings the login page back.
- **Find a container** (`/`): type a container number, or part of it (at least 3 letters or digits), such as the last digits from a phone call. A complete number is checked (ISO 6346 check digit) and opens its timeline; a part lists the first 20 matching containers.
- **Container timeline** (`/containers/{number}`): where the container is now, which department holds it and since when, where it came from and where it is expected next, total and waiting time, and all 14 stages in the port's order with the time spent in each visit and who recorded its entry and exit. Physical inspection and X-ray show as "not needed" for lanes other than red. The regulatory agencies that sampled the container are listed with each one's decision and time.
- **Departments** (`/departments`, `/departments/{code}`): each department's board from `GET /departments/{code}/containers`: counts per stage, and the containers waiting, longest first, each with where it came from and where it is expected next, with over-target rows highlighted. Filter by lane and day. The board refreshes every minute. The department's open alerts are at the top, for its own users, supervisors and admins; others see a note there instead. **My department** in the menu opens the signed-in user's own board.
- **Release times** (`/release-times`, supervisors and admins): the [release-time KPIs](#release-time-kpis) of a period, in total and by stage, regulatory agency and lane, with the X-ray hit rate.
- **Arabic and English**: the button at the top switches language and direction (right to left in Arabic), and the choice is remembered in the browser. Stage and department names come from the API in both languages. Times are shown in the port's time zone (`VITE_PORT_TIMEZONE`, default `Africa/Cairo`), with Latin digits in both languages.

Run `python -m app.seed_demo` first to have synthetic containers to look at.

This is for development. To serve the built web app, see [Production](#production).

### Tests and lint

```bash
cd backend
pytest
ruff check . && ruff format --check .
```

Frontend:

```bash
cd frontend
npm run lint && npm run typecheck && npm test
```

The backend tests use the `tracking_test` database (override with `TEST_DATABASE_URL`). They build the schema by running the migrations, so the migrations are tested too, and each test is rolled back.

CI runs the same steps on every pull request, and also starts the production setup below and checks it, see [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

## Production

`docker-compose.prod.yml` runs the whole platform on one machine. Requirements: Docker Engine 25 or newer with the Compose plugin (developed with Compose 5.8).

| Service | What it does |
| --- | --- |
| `web` | nginx: serves the built web app and forwards `/api/...` to `api`, so the browser sees one origin and no CORS setup is needed. The only service with a published port. |
| `api` | The FastAPI backend |
| `alerts` | The delay alert check, repeating every `ALERT_CHECK_INTERVAL_SECONDS` |
| `migrate` | Upgrades the database schema at each start, then exits |
| `db` | PostgreSQL 16, with its data in a volume separate from the development database's |

```bash
# 1. Settings: choose a database password
cp .env.example .env

# 2. Build and start everything
docker compose -f docker-compose.prod.yml up -d --build --wait

# 3. Create the first admin (asks for a password)
docker compose -f docker-compose.prod.yml exec api python -m app.create_user admin1 --role admin

# 4. Check it (reads only)
python scripts/check_deployment.py http://localhost:8080
```

The check covers the database too if `CHECK_USERNAME` and `CHECK_PASSWORD` are set in the environment, to a user of any role.

The web app is then at http://localhost:8080 and the interactive API docs at http://localhost:8080/api/docs. The API paths in this README are the same with `/api` in front, for example `http://localhost:8080/api/stages`.

- **Before opening it to other machines:** it listens on this machine only (`WEB_LISTEN=127.0.0.1:8080`), because it speaks plain HTTP, which would send passwords and login tokens unencrypted (issue #45). Put a server that does HTTPS in front of it, and limit who can reach it, before changing that.
- **Client addresses:** failed logins are also limited per client address, as the `web` service sees it. Behind another server, every user has that server's address, and failures by one can lock out all: configure `frontend/nginx.conf` to take the client address from that server (`set_real_ip_from` and `real_ip_header`), or set `LOGIN_MAX_FAILURES_PER_ADDRESS=0`.
- **Settings** are in `.env`, listed in [`.env.example`](.env.example); run step 2 again after changing them. `PORT_TIMEZONE` is also written into the web app when it is built, so it needs the `--build`.
- **Upgrading:** take a backup, `git pull`, then step 2 again. Migrations run by themselves, before the new API starts.
- **Backup:** `docker compose -f docker-compose.prod.yml exec -T db pg_dump -U tracking -Fc tracking > tracking.dump`. The file holds personal data (contacts), so store it accordingly.
- **Stopping:** `docker compose -f docker-compose.prod.yml down` keeps the data. Adding `-v` **deletes the database**.

## API overview

Everything except `/health`, `/auth/login` and the API docs needs a login, reading included.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness check |
| POST | `/auth/login`, `/auth/logout` | Sign in for a bearer token, or revoke it |
| GET | `/auth/me` | Who is signed in |
| GET, POST | `/users` | List or create user accounts (admin) |
| PATCH | `/users/{username}` | Change role, department, name or password, or disable (admin) |
| GET | `/audit-log` | Changes to stage targets, alert addresses and user accounts (admin) |
| GET | `/login-failures` | Failed logins of the last 90 days, by username or address (admin) |
| GET | `/departments`, `/stages` | Reference data: departments and the 14 stages in order |
| PATCH | `/stages/{code}` | Set or clear the stage's target time, in minutes, at this port (admin) |
| POST, GET | `/shipments`, `/shipments/{id}` | Register a shipment (bill of lading, ACID, vessel) |
| GET, PATCH | `/departments/{code}/contacts` | Where the department's alerts are emailed (admin) |
| GET | `/shipments/{id}/contacts` | The shipment's broker and importer (needs a login) |
| PUT, DELETE | `/shipments/{id}/contacts/{role}` | Set or delete the `broker` or `importer` |
| POST, GET | `/shipments/{id}/declarations` | Lodge a customs declaration |
| PATCH | `/declarations/{id}/lane` | Record the risk lane: green, blue, yellow or red |
| POST, GET | `/containers`, `/containers/{number}` | Register a container (ISO 6346 number) |
| GET | `/containers?q=...` | Find containers by part of the number (3 to 11 letters or digits; case, spaces and dashes ignored), those ending with it first |
| POST, GET | `/containers/{number}/events` | Record or list stage enter/exit events |
| GET | `/containers/{number}/timeline` | Current stage, dwell per stage, waiting and elapsed time, X-ray endorsement, holds and agency reviews |
| GET | `/containers/{number}/holds`, `/holds` | A container's holds, or open (or closed, or all) holds across containers |
| POST | `/holds/{id}/close` | Lift a hold with the signatures of the committee's head and members |
| GET | `/agencies` | Reference data: the regulatory agencies |
| GET, POST | `/containers/{number}/agency-reviews` | A container's agency reviews, or record that an agency drew its sample |
| POST | `/agency-reviews/{id}/decision` | Record the agency's decision: accepted or rejected |
| GET | `/agency-reviews` | Pending (or decided, or all) reviews across containers, by agency |
| GET | `/departments/{code}/containers` | Department dashboard: containers in its stages now, oldest first, and counts per stage |
| GET | `/alerts` | Delay alerts, filtered by department, status and kind |
| GET | `/alerts/summary` | How many alerts are open now, in total and per kind |
| GET | `/kpis/release-times`, `/kpis/release-times.csv` | Release-time KPIs for a date range, by stage, department, regulatory agency and lane, and the X-ray hit rate |

Example: an X-ray unit user signs in and records that a container is waiting for the scanner.

```bash
TOKEN=$(curl -s -X POST localhost:8000/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username": "xray1", "password": "..."}' | jq -r .access_token)

curl -X POST localhost:8000/containers/ZZZU0000010/events \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"stage_code": "xray_queue", "event_type": "enter", "occurred_at": "2026-03-01T10:00:00+02:00"}'
```

An event is refused with `409 Conflict` if it would make the path inconsistent: entering a stage the container is already in, leaving one it is not in, going back in time within a stage, X-ray for a non-red-lane container, a scan without an X-ray queue entry, or anything after gate-out.

### Inspection, X-ray and holds

The rules follow Damietta's order (see the study, stage 7):

- **Inspection before X-ray.** `xray_queue` and `xray_scan` can only be entered after a physical inspection visit has been exited.
- **Queue, then scan.** The wait for the scanner and the scan are separate stages. Record `enter` on `xray_queue` when the container starts waiting, and `enter` on `xray_scan` when the scan starts: that also records the exit from the queue at the same moment. Every scan, a repeat scan included, needs its own queue entry; with no wait at all, use the same time for both. A container that leaves the queue without a scan (the scanner is down, for example) is recorded with `exit` on `xray_queue`.
- **Endorsement on the scan.** The X-ray exit must carry the specialist's endorsement as `outcome`: `no_notes` (لا ملاحظات), `densities` (كثافات) or `suspicion` (اشتباه).
- **Return to inspection.** After `densities` or `suspicion`, `customs_release` is refused until the container has gone back to physical inspection and left it again.
- **Result of the return.** The exit of that return inspection must carry what it found as `outcome`: `violation_found` (وُجدت مخالفة) or `no_violation_found` (لم توجد مخالفة). A violation counts whether or not a seizure report was written. The first inspection, before the scan, needs no result.
- **Suspicion hold.** A `suspicion` exit must also carry `report_number` and `memo_number` (the report and the suspicion memo). It opens a hold raised by the X-ray unit and handed to the movement officer, and `customs_release` is refused while the hold is open. The case committee decides when it is lifted: `POST /holds/{id}/close` with the names of its head and members, once the container has been brought back to physical inspection. Only a `committee` user (or an admin, to correct mistakes) can record that. Holds lifted before migration `0016` show the movement officer who signed them then.
- **Upgrading to `0016`.** The inspection unit and supervisors can no longer lift a hold, so create a `committee` account before the next one has to be lifted.

```bash
curl -X POST localhost:8000/containers/ZZZU0000010/events \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"stage_code": "xray_scan", "event_type": "exit", "occurred_at": "2026-03-01T11:00:00+02:00",
       "outcome": "suspicion", "report_number": "TEST-RPT-1", "memo_number": "TEST-MEMO-1"}'

curl -X POST localhost:8000/holds/1/close \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"closed_at": "2026-03-01T15:00:00+02:00", "committee_head": "Test Head",
       "committee_members": ["Test Member A", "Test Member B"]}'
```

The timeline shows the endorsement of each scan, marks an inspection visit that is a return after X-ray, and lists the holds. On the department board an inspection row carries `after_xray` (the endorsement that sent it back, or `null` for a first inspection) and every row `open_hold`. Sample-based inspection under decree 548 of 2025 is not modelled yet.

#### Upgrading from a single X-ray stage

Migration `0012` splits the old `xray_scan` stage. Containers in it at that moment move to `xray_queue` with the same entry time, since a scan lasts only minutes. Finished X-ray visits stay on `xray_scan` and still hold queue and scan together, because the start of the scan was never recorded, so X-ray scan KPIs for periods before the upgrade are too high. A target that was set on `xray_scan` is replaced by the 5 minutes and kept in the audit log. Run `python -m app.alert_job` once just before upgrading, so that the first check afterwards does not hold old visits to the new target.

### Regulatory agencies

Several agencies can review the same container, and they all work in the one `agency_review` stage. So that the slowest one can be seen, each agency's review is also recorded on its own, from its **sample** to its **decision**. The agencies are the ones named in the study: `goeic`, `nfsa`, `agricultural_quarantine`, `veterinary_quarantine` and `drug_authority`.

```bash
curl -X POST localhost:8000/containers/ZZZU0000010/agency-reviews \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"agency_code": "nfsa", "sampled_at": "2026-03-01T10:00:00+02:00"}'

curl -X POST localhost:8000/agency-reviews/1/decision \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"decision": "accepted", "decided_at": "2026-03-02T09:00:00+02:00"}'
```

- **In parallel.** Any number of agencies can have a review open at the same time, one each per container. A sample may be drawn before the container enters `agency_review`, for example while it is open for physical inspection, as the study recommends.
- **Release waits for all of them.** `customs_release` is refused while an agency that drew a sample has not decided, or while an agency's latest decision is `rejected`. After a rejection the agency can draw a new sample, and its new decision then counts.
- **No release under reservation before the result.** The import rules (decree 770 of 2005, articles 85 and 86) allow moving goods to the importer's store before the laboratory result, but in Damietta the result comes first, so the system has no such release.
- **What the system cannot know.** Which agencies a container needs depends on the goods and is not modelled, so a container with no recorded sample is not stopped.
- Decisions are final, and no sample can be drawn after the container has entered `customs_release`.
- Samples and decisions are recorded by users of the `regulatory_agencies` department, or an admin. That department records for all the agencies.
- The `agency_review` stage is still recorded with enter and exit events, separately from the reviews. Visits from before migration `0013` have no reviews, because nobody recorded which agency they waited for.

### Logins and roles

Every request needs a login, reading included. `POST /auth/login` with a username and password returns a bearer token, valid for `ACCESS_TOKEN_HOURS` (default 12, about one shift); send it as `Authorization: Bearer <token>`. `POST /auth/logout` revokes it. The [delay alert job](#delay-alerts) deletes the record of a login 30 days after it expired or was revoked.

| Role | May |
| --- | --- |
| `department` | Belongs to one department. Records enter/exit events only for the stages that department owns, so customs inspection records physical inspection and the X-ray unit records the X-ray queue and scan, but neither can record the other's stage. Registers shipments, containers and declarations. Sees its own department's alerts. A `customs_risk` user also sets the declaration lane. |
| `committee` | Lifts X-ray suspicion holds, for the committee formed for the case. Records nothing else, and sees no alerts or reports. |
| `supervisor` | Sees every department's alerts and the KPI reports. Records nothing. |
| `admin` | Manages users and stage targets, reads the audit log, and may record any stage and set any lane, to correct mistakes. |

Every stage event records who recorded it (`recorded_by` in `GET /containers/{number}/events`, `entered_by` and `exited_by` for each visit in the timeline); events from before logins existed, and from the demo loader, have none.

Every signed-in user reads the full path of every container (containers, events, timeline, holds, agency reviews and all department boards), whatever their department, because each department needs to see where a container is before it arrives and after it leaves.

Create the first admin from the command line; after that, admins manage users through the API:

```bash
python -m app.create_user admin1 --role admin
curl -X POST localhost:8000/users -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"username": "xray1", "password": "...", "role": "department", "department_code": "customs_xray"}'
```

Accounts are disabled (`PATCH /users/{username}` with `{"is_active": false}`), never deleted, so events keep their author. Changing a user's role, department or password, or disabling them, signs them out everywhere. Passwords are hashed with scrypt and tokens are stored only as hashes.

**Repeated failed logins** are limited, so that a password cannot be guessed by trying:

- After 5 failures within 10 minutes (`LOGIN_MAX_FAILURES`, `LOGIN_LOCK_MINUTES`), logins with that username get `429 Too Many Requests`, even with the right password, until the failures are 10 minutes old. `Retry-After` says how many seconds are left, and the login page shows it in minutes. Trying during the wait does not make it longer.
- The same applies to a client address after 50 failures over all usernames (`LOGIN_MAX_FAILURES_PER_ADDRESS`, 0 turns it off). It is higher because an office can share one address.
- A successful login starts the username's count again, and a new password set by an admin unlocks the account at once. Logins that are already open keep working, so nobody is interrupted by someone else's guesses.
- An unknown username is locked in the same way, so the answer does not tell which accounts exist.

`GET /login-failures` (admin) lists the failures of the last 90 days: when, from which address, and for which account. An unknown username is not stored readably, because people sometimes type their password in that field, and passwords are never stored.

`GET /audit-log` (admin) lists every change to stage targets, alert addresses and user accounts: who, when, and the old and new value of each field. Passwords are never logged, only that one was changed.

### Department dashboard

`GET /departments/{code}/containers` answers "what is waiting on us right now?" for one department. For example, `customs_inspection` sees the red-lane containers in physical inspection, and `customs_xray` sees those that have moved on to X-ray after inspection, with the queue and the scan as separate stages.

- `containers`: the open stage visits, longest wait first, with lane, entry time, dwell so far, and `over_target` (`null` until the stage has a target time).
  - `came_from`: the last stage it left before entering this one, with its department.
  - `expected_next`: the next stage in the port's order that it has not visited, with its department. It is an expectation, not a rule: the red lane goes from inspection to the X-ray queue, the scan and the agencies, and after densities or a suspicion back to inspection; other lanes go straight to valuation, even if an agency has sampled the container. `null` at the end of the path, and while it depends on a lane not assigned yet. The container timeline has both fields too.
- `stages`: per stage, how many containers are in it now, and how many entered and left during `day`.
- Query parameters: `lane`, `shipment_id` (both also narrow the counts), `day` (`YYYY-MM-DD`, defaults to today at the port) and `limit`.

"Today" follows the port's time zone, set with `PORT_TIMEZONE` (default `Africa/Cairo`). Counts are of events, so a container that enters the same stage twice in a day counts twice.

```bash
curl -H "Authorization: Bearer $TOKEN" \
  'localhost:8000/departments/customs_inspection/containers?lane=red'
```

The board reads the containers in a stage now from `open_stage_visits`, a small table with one row per open visit, so it does not slow down as years of finished visits pile up. The stage event log stays the source of truth: a visit is open when a container's latest event in a stage is an `enter`, and a database trigger updates the table in the same transaction that records, changes or removes an event. The counts for the day come from the log, by event time. The lane and shipment filters run in the database too.

The table can only differ from the log if the trigger was bypassed, for example by restoring data with triggers disabled. To check it, and rebuild it from the log if needed (new events wait for the few seconds this takes):

```bash
python -m app.open_visits          # exit status 1 if they differ
python -m app.open_visits --fix
```

To measure it on synthetic data, point the benchmark at a database used only for that (it migrates it and adds containers):

```bash
cd backend
createdb -U tracking tracking_bench   # or any empty database
DATABASE_URL=postgresql+psycopg://tracking:tracking@localhost:5432/tracking_bench \
  python scripts/bench_department_board.py --containers 50000 --history-days 180
```

In a development container, a board took 20 to 35 ms on about 240,000 synthetic containers (5.4 million stage events over three years). Before the table of open visits it took 54 to 118 ms there, growing with the history. The trigger adds about 0.01 ms to each recorded event.

### Delay alerts

A periodic check opens an alert when a delay should reach the department that owns it, before the importer has to chase it:

- `stage_over_target`: a container has been in a stage longer than the stage's target. The alert opens at the moment the target was crossed and closes when the container leaves the stage. Physical inspection, the X-ray queue and the X-ray scan have separate targets, so a slow inspection is never charged to X-ray, and a long queue is never charged to the scan.
- `free_storage_ending`: the free storage period, counted from the container's first entry into the terminal yard, ends within `STORAGE_WARNING_DAYS` (default 1) or has already ended, and the container has not left the port. It belongs to the terminal operator and closes at gate-out.

Targets are in whole minutes. Only the X-ray scan starts with one: 5 minutes, from the project owner's work at the port. All the others, the X-ray queue and physical inspection included, start empty until there are real measurements, and a stage without a target never raises an alert. Set them per port:

```bash
curl -X PATCH localhost:8000/stages/valuation -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"target_minutes": 360}'
```

Run the check from cron or a scheduler, or keep it running:

```bash
python -m app.alert_job          # one check
python -m app.alert_job --loop   # every ALERT_CHECK_INTERVAL_SECONDS (default 300)
```

The check is derived entirely from the event log, so running it again changes nothing, and a run that was missed catches up on the next one. Each run ends by deleting old logins, see [Logins and roles](#logins-and-roles). Raising or removing a target closes the alerts that are no longer due.

A delay can also start and end between two runs: for example a container crosses the inspection target and leaves inspection within the same five minutes, or within the day when the check runs from a daily cron. The next run still stores it, as an alert that is already closed, with the same opening time (the deadline) and closing time (the exit, or gate-out for storage) it would have had. So `GET /alerts?status=closed` lists every visit that went over its target, however often the check runs. To find them, each run is logged in the `alert_checks` table, and the next run looks at the stage exits that happened, or were recorded, since then. The very first run has nothing to compare with and does not go back over older history, and a new or changed target applies only to exits from then on. An alert stored this way has a `created_at` later than its `closed_at`, and is never emailed, because it was never live.

`FREE_STORAGE_DAYS` defaults to 3, the average grace period cited in the study. Check it against the terminal's current tariff, or set it to 0 to turn the storage alert off.

`GET /alerts` lists open alerts oldest first. It needs a login: supervisors and admins see all alerts, a department user only their own department's. Filter with `department` (code), `status` (`open`, `closed` or `all`) and `kind`. `GET /alerts/summary` gives the number of open alerts under the same rules.

```bash
curl -H "Authorization: Bearer $TOKEN" 'localhost:8000/alerts?department=customs_xray'
```

### Alert emails

With a mail server configured, the alert check emails each alert when it opens:

| Alert | Emailed to |
| --- | --- |
| `stage_over_target` | the department that owns the stage, and its supervisor |
| `free_storage_ending` | the terminal operator and its supervisor, and the shipment's broker and importer |

A slow physical inspection therefore goes to the inspection unit and a slow X-ray scan to the X-ray unit. Set the mail server in `.env` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`), then the addresses:

```bash
curl -X PATCH localhost:8000/departments/customs_xray/contacts \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"alert_email": "xray@example.com", "supervisor_email": "xray-lead@example.com"}'

curl -X PUT localhost:8000/shipments/1/contacts/broker \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name": "Test Broker", "email": "broker@example.com"}'
```

- All new alerts of one check for the same address go in one email, in Arabic and English, with times at the port. Nobody sees the other recipients.
- Each alert is emailed **at most once** to each recipient. Deliveries are queued in `alert_deliveries` in the same transaction that opens the alert, and marked before the email is handed to the mail server. If the server is down or answers "try again later", the next check tries again for as long as the alert is open. If the connection breaks in the middle of sending, the email may have arrived, so it is marked `unknown` and not repeated; a row left in `sending` means the job was stopped at that point.
- There is no backlog: alerts that were already open when email was switched on, or when an address was filled in, are not sent.
- Contacts are personal data. Department addresses are visible to admins only, and shipment contacts to signed-in users. Deliveries record the role an email went to, not the address, and logs hold no addresses. Deleting a shipment contact removes it for good. The audit log does keep earlier department addresses, so prefer shared mailboxes to personal ones.

### Release-time KPIs

`GET /kpis/release-times` (supervisors and admins) gives the KPIs proposed in the study for a period, so they can be reviewed every week. Each one is a median and a 90th percentile over the containers measured, so a handful of very slow containers does not hide what usually happens. Like the WCO Time Release Study, each measure runs between two fixed, recorded points:

| Measure | From | To | Counted in the period of |
| --- | --- | --- | --- |
| `total_release` | first entry into `discharge_and_yard` | exit from `gate_out` | gate-out |
| `customs_release` | the declaration was lodged (`lodged_at`, or else entry into `pre_arrival_declaration`) | exit from `customs_release` (permit issued) | the permit |
| `post_release` | exit from `customs_release` | exit from `gate_out` | gate-out |
| `agencies` | the agency drew its sample | the agency's decision | the decision |
| `waiting` | time inside the total release window when the container was in no stage | | gate-out |
| `stages`, `departments` | entry into a stage | exit from it, one value per visit | the exit |

- `lanes`: for the containers that gated out in the period, how many were in each lane, their share, and their total release time. `lane: null` means no lane was recorded.
- `xray_hits`: how often an X-ray endorsement was right. For `suspicion` and `densities` separately: `checked` (return inspections that ended in the period with a result), `violations` (those that found one) and `rate` (violations / checked, `null` when nothing was checked). The hit rate of the X-ray unit is the `suspicion` line; `densities` only means the image was unclear. `without_result` counts returns from before the result was required; they are left out of the rate, not counted as misses. In the CSV the rate is in the `share` column.
- `over_target_now`: how many containers are in a stage longer than its target right now, per stage, per department and in total. It is a snapshot at the time of the request, not part of the period.
- `agencies`: the time of each regulatory agency, and `pending_now`, how many reviews wait for its decision at the time of the request. Agencies work in parallel, so their times overlap: compare them, do not add them up.
- Query parameters: `start` and `end` are port days, both included (default: the seven days up to today; at most 366 days). `lane` limits the whole report to one lane.
- Times are in seconds. Percentiles use linear interpolation, the same as PostgreSQL's `percentile_cont` and most spreadsheets.
- Because the declaration is usually lodged before the vessel arrives, `customs_release` can be longer than `total_release`, which starts at discharge.

Physical inspection, the X-ray queue and the X-ray scan are separate stages, so the report shows each one's time on its own. The time between leaving inspection and joining the X-ray queue counts as waiting; the time in the queue does not, because it belongs to the X-ray unit. The `customs_xray` line under `departments` mixes queue visits and scan visits, so read the two stage lines instead.

`GET /kpis/release-times.csv` returns the same report as a CSV file, one row per measure, with times in hours, ready for a spreadsheet:

```bash
curl -OJ -H "Authorization: Bearer $TOKEN" \
  'localhost:8000/kpis/release-times.csv?start=2026-03-01&end=2026-03-07'
```

The report is computed in SQL (`app/kpi_queries.py`), so container histories are never loaded into the API process. `app/kpis.py` keeps the definition of every measure as plain Python, and the tests check that both give exactly the same report on random synthetic paths. Change a measure in both. To time the report on synthetic data, use a benchmark database like the one for the department board:

```bash
DATABASE_URL=postgresql+psycopg://tracking:tracking@localhost:5432/tracking_bench \
  python scripts/bench_kpis.py --containers 50000 --history-days 365
```

In a development container with 50,000 synthetic containers spread over a year (about 1.1 million stage events), all lanes together:

| Period | Loading histories (before) | SQL (now) |
| --- | --- | --- |
| 7 days | 1.6 s | 0.15 to 0.3 s |
| 30 days | 2.3 s | 0.5 s |
| 90 days | 4.8 s | 1.5 s |
| 366 days | 12.7 s | 4.4 s |

## Data

All data in this repository, including the tests and the demo loader, is synthetic, and so are the test users and passwords. Email addresses use domains reserved for examples, and the demo loader's (`demo.invalid`) can never receive mail. Container owner codes such as `ZZZU` are made up, and no real shipments, people or customs records are used.
