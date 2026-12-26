"""agency reviews: one sample and decision per regulatory agency

All agencies share the ``agency_review`` stage, so its time says how long the
slowest one took, not which one it was. Each agency's review now has its own
row, from the sample to the decision, and reviews run in parallel.

Seeds the agencies named in docs/container-path-damietta.md. Stage visits from
before this migration get no reviews: nobody recorded which agency they were
waiting for.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (code, name, name_ar)
AGENCIES = [
    ("goeic", "General Organization for Export and Import Control (GOEIC)", "الهيئة العامة للرقابة على الصادرات والواردات"),
    ("nfsa", "National Food Safety Authority (NFSA)", "الهيئة القومية لسلامة الغذاء"),
    ("agricultural_quarantine", "Agricultural quarantine", "الحجر الزراعي"),
    ("veterinary_quarantine", "Veterinary quarantine", "الحجر البيطري"),
    ("drug_authority", "Egyptian Drug Authority (EDA)", "هيئة الدواء المصرية"),
]  # fmt: skip


def upgrade() -> None:
    agencies = op.create_table(
        "agencies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("name_ar", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agencies")),
        sa.UniqueConstraint("code", name=op.f("uq_agencies_code")),
    )
    op.bulk_insert(agencies, [{"code": c, "name": n, "name_ar": a} for c, n, a in AGENCIES])

    op.create_table(
        "agency_reviews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("container_id", sa.Integer(), nullable=False),
        sa.Column("agency_id", sa.Integer(), nullable=False),
        sa.Column("sampled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decision",
            sa.Enum("accepted", "rejected", name="agency_decision"),
            nullable=True,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("sampled_by", sa.Integer(), nullable=True),
        sa.Column("decided_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(decided_at IS NULL) = (decision IS NULL)",
            name=op.f("ck_agency_reviews_decided_with_decision"),
        ),
        sa.CheckConstraint(
            "decided_at IS NULL OR decided_at >= sampled_at",
            name=op.f("ck_agency_reviews_decided_after_sampled"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_id"], ["agencies.id"], name=op.f("fk_agency_reviews_agency_id_agencies")
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_agency_reviews_container_id_containers"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_agency_reviews_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["sampled_by"], ["users.id"], name=op.f("fk_agency_reviews_sampled_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agency_reviews")),
    )
    op.create_index(op.f("ix_agency_reviews_container_id"), "agency_reviews", ["container_id"])
    op.create_index(op.f("ix_agency_reviews_decided_at"), "agency_reviews", ["decided_at"])
    op.create_index(
        "uq_agency_reviews_pending",
        "agency_reviews",
        ["container_id", "agency_id"],
        unique=True,
        postgresql_where=sa.text("decided_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("agency_reviews")
    op.drop_table("agencies")
    sa.Enum(name="agency_decision").drop(op.get_bind(), checkfirst=True)
