"""open stage visits: keep the department board independent of years of history

The board used to find open visits by comparing every event ever recorded for
a stage with the ones after it, so its work grew with the history. The new
table ``open_stage_visits`` holds only the visits that are open now.

It is a copy of what the event log says, so the database itself keeps it in
step: a trigger on ``stage_events`` looks up the latest event of the container
in the stage after every insert, update and delete, in the same transaction.
``python -m app.open_visits`` compares the two.

Creating the trigger blocks new stage events until this migration commits, so
none can slip in between the trigger and the backfill.

Revision ID: 0015
Revises: 0014
Create Date: 2027-01-01

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REFRESH_FUNCTION = """
CREATE FUNCTION refresh_open_stage_visit(p_container_id integer, p_stage_id integer)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    latest record;
BEGIN
    -- One writer at a time per container. The next statement then sees what
    -- the writers before it committed. The API already holds a stronger lock.
    PERFORM 1 FROM containers WHERE id = p_container_id FOR NO KEY UPDATE;

    SELECT id, event_type, occurred_at INTO latest
    FROM stage_events
    WHERE stage_id = p_stage_id AND container_id = p_container_id
    ORDER BY occurred_at DESC, id DESC
    LIMIT 1;

    IF latest.event_type = 'enter' THEN
        INSERT INTO open_stage_visits (stage_id, container_id, event_id, entered_at)
        VALUES (p_stage_id, p_container_id, latest.id, latest.occurred_at)
        ON CONFLICT (stage_id, container_id) DO UPDATE
        SET event_id = excluded.event_id, entered_at = excluded.entered_at;
    ELSE  -- an exit, or no event left
        DELETE FROM open_stage_visits
        WHERE stage_id = p_stage_id AND container_id = p_container_id;
    END IF;
END
$$
"""

TRIGGER_FUNCTION = """
CREATE FUNCTION stage_events_refresh_open_visit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        PERFORM refresh_open_stage_visit(OLD.container_id, OLD.stage_id);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM refresh_open_stage_visit(NEW.container_id, NEW.stage_id);
    END IF;
    RETURN NULL;
END
$$
"""

TRIGGER = """
CREATE TRIGGER stage_events_open_visit
AFTER INSERT OR DELETE OR UPDATE OF container_id, stage_id, event_type, occurred_at
ON stage_events
FOR EACH ROW EXECUTE FUNCTION stage_events_refresh_open_visit()
"""

BACKFILL = """
INSERT INTO open_stage_visits (stage_id, container_id, event_id, entered_at)
SELECT stage_id, container_id, id, occurred_at
FROM (
    SELECT DISTINCT ON (stage_id, container_id)
        stage_id, container_id, id, occurred_at, event_type
    FROM stage_events
    ORDER BY stage_id, container_id, occurred_at DESC, id DESC
) latest
WHERE event_type = 'enter'
"""


def upgrade() -> None:
    op.create_table(
        "open_stage_visits",
        sa.Column("stage_id", sa.Integer(), nullable=False),
        sa.Column("container_id", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("entered_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["stage_id"], ["stages.id"], name=op.f("fk_open_stage_visits_stage_id_stages")
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_open_stage_visits_container_id_containers"),
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["stage_events.id"],
            name=op.f("fk_open_stage_visits_event_id_stage_events"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("stage_id", "container_id", name=op.f("pk_open_stage_visits")),
        sa.UniqueConstraint("event_id", name=op.f("uq_open_stage_visits_event_id")),
    )
    op.execute(REFRESH_FUNCTION)
    op.execute(TRIGGER_FUNCTION)
    op.execute(TRIGGER)
    op.execute(BACKFILL)


def downgrade() -> None:
    op.execute("DROP TRIGGER stage_events_open_visit ON stage_events")
    op.execute("DROP FUNCTION stage_events_refresh_open_visit()")
    op.execute("DROP FUNCTION refresh_open_stage_visit(integer, integer)")
    op.drop_table("open_stage_visits")
