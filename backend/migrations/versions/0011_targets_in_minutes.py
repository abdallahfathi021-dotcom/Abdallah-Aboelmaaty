"""stage targets in minutes instead of whole hours

An X-ray scan should take about 5 minutes, which a whole number of hours
cannot express (issue #14). Existing targets, and the target copied on each
alert, keep their value: 6 hours becomes 360 minutes.

Downgrading rounds up to whole hours, so a target under an hour becomes one
hour.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-23

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint("target_hours_positive", "stages", type_="check")
    for table in ("stages", "alerts"):
        op.alter_column(table, "target_hours", new_column_name="target_minutes")
        op.execute(f"UPDATE {table} SET target_minutes = target_minutes * 60")
    op.create_check_constraint(
        "target_minutes_positive", "stages", "target_minutes IS NULL OR target_minutes > 0"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("target_minutes_positive", "stages", type_="check")
    for table in ("stages", "alerts"):
        op.execute(f"UPDATE {table} SET target_minutes = ceil(target_minutes / 60.0)")
        op.alter_column(table, "target_minutes", new_column_name="target_hours")
    op.create_check_constraint(
        "target_hours_positive", "stages", "target_hours IS NULL OR target_hours > 0"
    )
