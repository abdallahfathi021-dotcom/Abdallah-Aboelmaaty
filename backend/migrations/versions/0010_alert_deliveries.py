"""alert deliveries: email each new alert at most once

One row per alert and audience (the department, its supervisor, the broker or
the importer), queued when the alert opens. The unique constraint and the
status keep an alert from being emailed twice to the same audience (issue
#13). Alerts that are already open are not queued.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-22

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AUDIENCE = sa.Enum("department", "supervisor", "broker", "importer", name="alert_audience")
STATUS = sa.Enum(
    "pending", "sending", "sent", "failed", "unknown", "skipped", name="delivery_status"
)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "alert_deliveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("alert_id", sa.Integer(), nullable=False),
        sa.Column("audience", AUDIENCE, nullable=False),
        sa.Column("status", STATUS, nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=100), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["alerts.id"], name=op.f("fk_alert_deliveries_alert_id_alerts")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_deliveries")),
        sa.UniqueConstraint("alert_id", "audience", name=op.f("uq_alert_deliveries_alert_id")),
    )
    op.create_index(
        "ix_alert_deliveries_pending",
        "alert_deliveries",
        ["id"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("alert_deliveries")
    STATUS.drop(op.get_bind(), checkfirst=True)
    AUDIENCE.drop(op.get_bind(), checkfirst=True)
