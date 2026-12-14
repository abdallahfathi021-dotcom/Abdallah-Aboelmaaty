"""Request and response bodies for the API."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app import container_number
from app.models import AlertKind, EventType, Lane, UserRole


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DepartmentOut(ORMModel):
    id: int
    code: str
    name: str
    name_ar: str


class StageOut(ORMModel):
    id: int
    code: str
    sequence: int
    name: str
    name_ar: str
    department: DepartmentOut
    target_hours: int | None
    red_lane_only: bool


# Upper bound only guards against typos (hours entered as minutes and so on).
MAX_TARGET_HOURS = 24 * 90


class StageTargetUpdate(BaseModel):
    """New target time for a stage. ``null`` removes the target."""

    target_hours: int | None = Field(ge=1, le=MAX_TARGET_HOURS)


class ShipmentCreate(BaseModel):
    bill_of_lading: str = Field(min_length=1, max_length=50)
    acid: str | None = Field(default=None, max_length=50)
    vessel_name: str | None = Field(default=None, max_length=200)
    expected_arrival_at: AwareDatetime | None = None
    actual_arrival_at: AwareDatetime | None = None


class ShipmentOut(ORMModel):
    id: int
    bill_of_lading: str
    acid: str | None
    vessel_name: str | None
    expected_arrival_at: datetime | None
    actual_arrival_at: datetime | None


class DeclarationCreate(BaseModel):
    number: str = Field(min_length=1, max_length=50)
    hs_code: str | None = Field(default=None, max_length=20)
    declared_value: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    lane: Lane | None = None
    lodged_at: AwareDatetime | None = None


class DeclarationOut(ORMModel):
    id: int
    shipment_id: int
    number: str
    hs_code: str | None
    declared_value: Decimal | None
    currency: str | None
    lane: Lane | None
    lodged_at: datetime | None


class DeclarationLaneUpdate(BaseModel):
    lane: Lane


class ContainerCreate(BaseModel):
    number: str
    size_type: str | None = Field(default=None, pattern=r"^[0-9A-Z]{4}$")
    seal_number: str | None = Field(default=None, max_length=50)
    package_count: int | None = Field(default=None, ge=0)
    shipment_id: int | None = None

    @field_validator("number")
    @classmethod
    def valid_iso6346(cls, value: str) -> str:
        value = container_number.normalize(value)
        if not container_number.is_valid(value):
            raise ValueError("not a valid ISO 6346 container number")
        return value


class ContainerOut(ORMModel):
    id: int
    number: str
    size_type: str | None
    seal_number: str | None
    package_count: int | None
    shipment_id: int | None


class StageEventCreate(BaseModel):
    stage_code: str
    event_type: EventType
    occurred_at: AwareDatetime
    outcome: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class StageEventOut(ORMModel):
    id: int
    stage_code: str
    department_code: str
    event_type: EventType
    occurred_at: datetime
    recorded_at: datetime
    outcome: str | None
    notes: str | None
    # Username of whoever recorded it; empty for events from before logins.
    recorded_by: str | None = Field(validation_alias="recorded_by_username")


class StageVisitOut(BaseModel):
    stage_code: str
    stage_name: str
    department_code: str
    entered_at: datetime
    exited_at: datetime | None
    is_open: bool
    dwell_seconds: int


class StageTotalOut(BaseModel):
    stage_code: str
    stage_name: str
    total_seconds: int


class TimelineOut(BaseModel):
    container_number: str
    lane: Lane | None
    started_at: datetime | None
    completed_at: datetime | None
    elapsed_seconds: int
    waiting_seconds: int
    current: list[StageVisitOut]
    visits: list[StageVisitOut]
    stage_totals: list[StageTotalOut]
    as_of: datetime


class BoardStageOut(BaseModel):
    stage_code: str
    stage_name: str
    stage_name_ar: str
    target_hours: int | None
    in_stage_now: int
    entered_on_day: int
    left_on_day: int


class BoardContainerOut(BaseModel):
    container_number: str
    shipment_id: int | None
    lane: Lane | None
    stage_code: str
    entered_at: datetime
    dwell_seconds: int
    # None when the stage has no target time yet.
    over_target: bool | None


class DepartmentBoardOut(BaseModel):
    department: DepartmentOut
    as_of: datetime
    day: date
    timezone: str
    stages: list[BoardStageOut]
    total_containers: int
    containers: list[BoardContainerOut]


class AlertOut(BaseModel):
    id: int
    kind: AlertKind
    status: Literal["open", "closed"]
    container_number: str
    stage_code: str
    department_code: str
    visit_entered_at: datetime
    due_at: datetime
    opened_at: datetime
    closed_at: datetime | None
    close_reason: str | None
    target_hours: int | None


class KpiSummaryOut(BaseModel):
    """Median and 90th percentile, in seconds. Both are null when count is 0."""

    count: int
    median_seconds: int | None
    p90_seconds: int | None


class KpiStageOut(BaseModel):
    stage_code: str
    stage_name: str
    stage_name_ar: str
    department_code: str
    target_hours: int | None
    # Finished visits that ended in the period.
    visits: KpiSummaryOut
    # Containers in the stage longer than its target right now.
    over_target_now: int


class KpiDepartmentOut(BaseModel):
    department_code: str
    department_name: str
    department_name_ar: str
    visits: KpiSummaryOut
    over_target_now: int


class KpiLaneOut(BaseModel):
    # Null for containers whose lane has not been recorded.
    lane: Lane | None
    containers: int
    share: float
    total_release: KpiSummaryOut


class KpiReportOut(BaseModel):
    start: date
    end: date
    timezone: str
    lane: Lane | None
    as_of: datetime
    total_release: KpiSummaryOut
    customs_release: KpiSummaryOut
    post_release: KpiSummaryOut
    waiting: KpiSummaryOut
    stages: list[KpiStageOut]
    departments: list[KpiDepartmentOut]
    lanes: list[KpiLaneOut]
    over_target_now: int


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=200)


class UserOut(ORMModel):
    id: int
    username: str
    full_name: str | None
    role: UserRole
    department_code: str | None
    is_active: bool
    created_at: datetime


class LoginOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserOut


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    password: str = Field(max_length=200)
    role: UserRole
    department_code: str | None = None
    full_name: str | None = Field(default=None, max_length=200)


class UserUpdate(BaseModel):
    """Only the fields that are sent are changed."""

    full_name: str | None = Field(default=None, max_length=200)
    role: UserRole | None = None
    department_code: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, max_length=200)


class AuditEntryOut(ORMModel):
    id: int
    created_at: datetime
    username: str | None
    action: str
    entity_type: str
    entity_key: str
    changes: dict
