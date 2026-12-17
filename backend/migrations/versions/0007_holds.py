"""holds: X-ray suspicion stops release until it is lifted

A container whose X-ray image is endorsed "suspicion" gets a hold with the
report and suspicion memo numbers. The movement officer and a committee
close it after the container is opened in the yard; customs release is
refused while it is open.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "holds",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("container_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Enum("xray_suspicion", name="hold_reason"), nullable=False),
        sa.Column("report_number", sa.String(length=50), nullable=False),
        sa.Column("memo_number", sa.String(length=50), nullable=False),
        sa.Column("raised_by_event_id", sa.Integer(), nullable=False),
        sa.Column("raised_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raised_department_id", sa.Integer(), nullable=False),
        sa.Column("raised_by", sa.Integer(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("movement_officer", sa.String(length=200), nullable=True),
        sa.Column("committee_members", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("close_notes", sa.Text(), nullable=True),
        sa.Column("closed_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(closed_at IS NULL) = (movement_officer IS NULL)"
            " AND (closed_at IS NULL) = (committee_members IS NULL)",
            name=op.f("ck_holds_closed_with_signatures"),
        ),
        sa.CheckConstraint(
            "closed_at IS NULL OR closed_at >= raised_at",
            name=op.f("ck_holds_closed_after_raised"),
        ),
        sa.ForeignKeyConstraint(["closed_by"], ["users.id"], name=op.f("fk_holds_closed_by_users")),
        sa.ForeignKeyConstraint(
            ["container_id"], ["containers.id"], name=op.f("fk_holds_container_id_containers")
        ),
        sa.ForeignKeyConstraint(["raised_by"], ["users.id"], name=op.f("fk_holds_raised_by_users")),
        sa.ForeignKeyConstraint(
            ["raised_by_event_id"],
            ["stage_events.id"],
            name=op.f("fk_holds_raised_by_event_id_stage_events"),
        ),
        sa.ForeignKeyConstraint(
            ["raised_department_id"],
            ["departments.id"],
            name=op.f("fk_holds_raised_department_id_departments"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_holds")),
        sa.UniqueConstraint("raised_by_event_id", name=op.f("uq_holds_raised_by_event_id")),
    )
    op.create_index(op.f("ix_holds_container_id"), "holds", ["container_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_holds_container_id"), table_name="holds")
    op.drop_table("holds")
    sa.Enum(name="hold_reason").drop(op.get_bind(), checkfirst=True)
