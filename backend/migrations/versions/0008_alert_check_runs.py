"""alert check runs: catch delays that start and end between two checks

Each run of the alert check is logged in ``alert_checks``. The next run
reads the latest row to find the stage exits that are new to it, so a
container that crossed a stage target and left the stage between two runs
still gets an over-target alert, stored already closed (issue #12). The
index on ``stage_events.recorded_at`` lets that run also find exits that
were recorded late.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "alert_checks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "ran_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("opened", sa.Integer(), nullable=False),
        sa.Column("closed", sa.Integer(), nullable=False),
        sa.Column("missed", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_checks")),
    )
    op.create_index(
        op.f("ix_stage_events_recorded_at"), "stage_events", ["recorded_at"], unique=False
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_stage_events_recorded_at"), table_name="stage_events")
    op.drop_table("alert_checks")
