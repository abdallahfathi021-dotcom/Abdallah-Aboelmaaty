"""committee lifts holds: signed by its head and members, recorded by its own role

The committee formed for an X-ray suspicion decides when the hold is lifted,
not the movement officer. Lifting now needs the name of the committee's head,
and is recorded by a user with the new role ``committee``.

Holds lifted before this keep the movement officer's name they were signed
with; nobody knows who headed those committees.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'committee' BEFORE 'supervisor'")
    op.add_column("holds", sa.Column("committee_head", sa.String(length=200), nullable=True))
    op.drop_constraint(op.f("ck_holds_closed_with_signatures"), "holds", type_="check")
    op.create_check_constraint(
        op.f("ck_holds_closed_with_signatures"),
        "holds",
        "(closed_at IS NULL) = (coalesce(committee_head, movement_officer) IS NULL)"
        " AND (closed_at IS NULL) = (committee_members IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_holds_closed_with_signatures"), "holds", type_="check")
    # The old schema has one place for the first signature.
    op.execute(
        "UPDATE holds SET movement_officer = committee_head WHERE committee_head IS NOT NULL"
    )
    op.create_check_constraint(
        op.f("ck_holds_closed_with_signatures"),
        "holds",
        "(closed_at IS NULL) = (movement_officer IS NULL)"
        " AND (closed_at IS NULL) = (committee_members IS NULL)",
    )
    op.drop_column("holds", "committee_head")

    # PostgreSQL cannot drop an enum value, so the type is made again. The
    # committee's accounts stay, for the holds they lifted, but are disabled.
    op.drop_constraint(op.f("ck_users_department_matches_role"), "users", type_="check")
    op.execute("ALTER TABLE users ALTER COLUMN role TYPE text USING role::text")
    op.execute("UPDATE users SET role = 'supervisor', is_active = false WHERE role = 'committee'")
    op.execute("DROP TYPE user_role")
    op.execute("CREATE TYPE user_role AS ENUM ('department', 'supervisor', 'admin')")
    op.execute("ALTER TABLE users ALTER COLUMN role TYPE user_role USING role::user_role")
    op.create_check_constraint(
        op.f("ck_users_department_matches_role"),
        "users",
        "(role = 'department') = (department_id IS NOT NULL)",
    )
