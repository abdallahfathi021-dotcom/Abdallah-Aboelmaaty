"""login failures: count failed logins, to limit password guessing

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-30

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "login_failures",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("username_key", sa.String(length=64), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("client_address", sa.String(length=50), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_login_failures_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_failures")),
    )
    op.create_index(op.f("ix_login_failures_occurred_at"), "login_failures", ["occurred_at"])
    op.create_index(op.f("ix_login_failures_user_id"), "login_failures", ["user_id"])
    op.create_index(
        "ix_login_failures_username_key_occurred_at",
        "login_failures",
        ["username_key", "occurred_at"],
    )
    op.create_index(
        "ix_login_failures_client_address_occurred_at",
        "login_failures",
        ["client_address", "occurred_at"],
    )


def downgrade() -> None:
    op.drop_table("login_failures")
