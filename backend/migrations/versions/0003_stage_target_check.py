"""stage target hours must be positive

Target hours become editable per port through the API, so the database
refuses zero or negative targets as a last line of defence.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "target_hours_positive", "stages", "target_hours IS NULL OR target_hours > 0"
    )


def downgrade() -> None:
    op.drop_constraint("target_hours_positive", "stages", type_="check")
