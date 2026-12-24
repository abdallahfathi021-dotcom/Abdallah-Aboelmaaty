"""reference departments and stages

Seeds the departments and the 13 stages of the final-import container path
described in docs/container-path-damietta.md. The order follows Damietta,
where physical inspection comes before the X-ray scan.

Target hours are left empty on purpose: they are set per port once real
measurements exist (see the alerts milestone).

Downgrading deletes every stage event along with the stages.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (code, name, name_ar)
DEPARTMENTS = [
    (
        "customs_pre_arrival",
        "Customs: pre-arrival registration",
        "الجمارك: التسجيل المسبق والبيانات",
    ),
    ("port_authority", "Port authority", "هيئة الميناء"),
    ("terminal_operator", "Terminal operator", "شركة المحطة"),
    ("shipping_line", "Shipping agent / line", "التوكيل الملاحي / الخط الملاحي"),
    ("customs_risk", "Customs: risk management and tariff", "الجمارك: إدارة المخاطر والتصنيف"),
    ("customs_inspection", "Customs: physical inspection", "الجمارك: المعاينة الفعلية"),
    ("customs_xray", "Customs: X-ray scanning", "الجمارك: الفحص بالأشعة"),
    ("regulatory_agencies", "Regulatory agencies", "الجهات الرقابية"),
    ("customs_valuation", "Customs: valuation", "الجمارك: التثمين"),
    ("customs_accounts", "Customs: duties and payment", "الجمارك: الحسابات والسداد"),
    ("customs_release", "Customs: release", "الجمارك: الإفراج"),
    ("customs_gate", "Customs: exit gate", "الجمارك: بوابة الخروج"),
]

# (sequence, code, name, name_ar, department_code, red_lane_only)
STAGES = [
    (1, "pre_registration", "Advance cargo registration", "التسجيل المسبق للشحنة", "customs_pre_arrival", False),
    (2, "pre_arrival_declaration", "Pre-arrival declaration and manifest", "البيان المسبق والمانيفست", "customs_pre_arrival", False),
    (3, "vessel_arrival", "Vessel arrival and berthing", "وصول السفينة والرسو", "port_authority", False),
    (4, "discharge_and_yard", "Discharge and yard storage", "التفريغ والتخزين في الساحة", "terminal_operator", False),
    (5, "classification_and_lane", "Classification and lane assignment", "التصنيف وتحديد المسار", "customs_risk", False),
    (6, "physical_inspection", "Physical inspection and sampling", "المعاينة الفعلية وسحب العينات", "customs_inspection", True),
    (7, "xray_scan", "X-ray scan", "الفحص بالأشعة", "customs_xray", True),
    (8, "agency_review", "Regulatory agency review", "موافقة الجهات الرقابية", "regulatory_agencies", False),
    (9, "valuation", "Valuation", "التثمين", "customs_valuation", False),
    (10, "duty_payment", "Duty assessment and payment", "حساب الرسوم والسداد", "customs_accounts", False),
    (11, "customs_release", "Customs release permit", "إذن الإفراج الجمركي", "customs_release", False),
    (12, "terminal_and_line_clearance", "Terminal charges and delivery order", "مستحقات المحطة وإذن التسليم", "shipping_line", False),
    (13, "gate_out", "Gate-out", "الخروج من البوابة", "customs_gate", False),
]  # fmt: skip


def upgrade() -> None:
    departments = sa.table(
        "departments",
        sa.column("id", sa.Integer),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("name_ar", sa.String),
    )
    stages = sa.table(
        "stages",
        sa.column("code", sa.String),
        sa.column("sequence", sa.Integer),
        sa.column("name", sa.String),
        sa.column("name_ar", sa.String),
        sa.column("department_id", sa.Integer),
        sa.column("target_hours", sa.Integer),
        sa.column("red_lane_only", sa.Boolean),
    )
    op.bulk_insert(
        departments,
        [{"code": c, "name": n, "name_ar": a} for c, n, a in DEPARTMENTS],
    )
    bind = op.get_bind()
    dept_ids = dict(bind.execute(sa.select(departments.c.code, departments.c.id)).all())
    op.bulk_insert(
        stages,
        [
            {
                "sequence": seq,
                "code": code,
                "name": name,
                "name_ar": name_ar,
                "department_id": dept_ids[dept],
                "target_hours": None,
                "red_lane_only": red_only,
            }
            for seq, code, name, name_ar, dept, red_only in STAGES
        ],
    )


def downgrade() -> None:
    # Stage events mean nothing without their stage, and would block its
    # deletion (issue #16). Containers, shipments and declarations are kept.
    op.execute("DELETE FROM stage_events")
    op.execute("DELETE FROM stages")
    op.execute("DELETE FROM departments")
