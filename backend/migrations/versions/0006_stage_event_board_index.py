"""index stage events by stage, container and time for department boards

The department board looks for each container's latest event in a stage.
This index lets PostgreSQL answer that from the index alone. It starts with
``stage_id``, so the single-column index on ``stage_id`` is no longer needed.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(
        "ix_stage_events_stage_container_time",
        "stage_events",
        ["stage_id", "container_id", "occurred_at", "id"],
        unique=False,
        postgresql_include=["event_type"],
    )
    op.drop_index("ix_stage_events_stage_id", table_name="stage_events")


def downgrade() -> None:
    """Downgrade schema."""
    op.create_index("ix_stage_events_stage_id", "stage_events", ["stage_id"], unique=False)
    op.drop_index("ix_stage_events_stage_container_time", table_name="stage_events")
