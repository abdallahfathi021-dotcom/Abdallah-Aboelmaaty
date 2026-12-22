"""alert contacts: where delay alerts are emailed

Each department gets an alert mailbox and its supervisor's address, both
empty until an admin sets them. A shipment can name its broker and importer,
who are warned when its free storage period is ending (issue #13).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-22

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("departments", sa.Column("alert_email", sa.String(length=254), nullable=True))
    op.add_column(
        "departments", sa.Column("supervisor_email", sa.String(length=254), nullable=True)
    )
    op.create_table(
        "shipment_contacts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("shipment_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.Enum("broker", "importer", name="contact_role"), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_contacts_shipment_id_shipments"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_contacts")),
        sa.UniqueConstraint("shipment_id", "role", name=op.f("uq_shipment_contacts_shipment_id")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("shipment_contacts")
    sa.Enum(name="contact_role").drop(op.get_bind(), checkfirst=True)
    op.drop_column("departments", "supervisor_email")
    op.drop_column("departments", "alert_email")
