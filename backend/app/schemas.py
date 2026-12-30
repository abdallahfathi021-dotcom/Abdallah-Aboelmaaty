"""Request and response bodies for the API."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app import container_number
from app.models import (
    AgencyDecision,
    AlertKind,
    ContactRole,
    EventType,
    HoldReason,
    Lane,
    UserRole,
    XrayEndorsement,
)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# One plain ASCII address: no display name, no spaces and no line breaks, so it
# is safe to use as a mail header.
EmailAddress = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        max_length=254,
        pattern=r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$",
    ),
]


class DepartmentOut(ORMModel):
    id: int
    code: str
    name: str
    name_ar: str


class DepartmentContactsOut(ORMModel):
    code: str
    alert_email: str | None
    supervisor_email: str | None


class DepartmentContactsUpdate(BaseModel):
    """Only the fields that are sent are changed. ``null`` removes an address."""

    alert_email: EmailAddress | None = None
    supervisor_email: EmailAddress | None = None


class StageOut(ORMModel):
    id: int
    code: str
    sequence: int
    name: str
    name_ar: str
    department: DepartmentOut
    target_minutes: int | None
    red_lane_only: bool


# 90 days. The upper bound only guards against typos.
MAX_TARGET_MINUTES = 90 * 24 * 60


class StageTargetUpdate(BaseModel):
    """New target time for a stage, in minutes. ``null`` removes the target."""

    target_minutes: int | None = Field(ge=1, le=MAX_TARGET_MINUTES)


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


class ShipmentContactIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    email: EmailAddress


class ShipmentContactOut(ORMModel):
    role: ContactRole
    name: str
    email: str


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
    # For an X-ray exit: the endorsement, one of no_notes, densities, suspicion.
    # For the exit of a return inspection after densities or suspicion: the
    # result, violation_found or no_violation_found.
    outcome: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)
    # Only with a "suspicion" endorsement: the X-ray unit's report (محضر) and
    # suspicion memo (مذكرة اشتباه). Both open a hold on the container.
    report_number: str | None = Field(default=None, min_length=1, max_length=50)
    memo_number: str | None = Field(default=None, min_length=1, max_length=50)

    @model_validator(mode="after")
    def suspicion_papers(self) -> "StageEventCreate":
        suspicion = (
            self.stage_code == "xray_scan"
            and self.event_type is EventType.EXIT
            and self.outcome == XrayEndorsement.SUSPICION
        )
        papers = (self.report_number, self.memo_number)
        if suspicion and None in papers:
            raise ValueError("a suspicion endorsement needs report_number and memo_number")
        if not suspicion and papers != (None, None):
            raise ValueError(
                "report_number and memo_number go only with an X-ray exit endorsed suspicion"
            )
        return self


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


class HoldOut(ORMModel):
    id: int
    container_number: str
    reason: HoldReason
    status: Literal["open", "closed"]
    report_number: str
    memo_number: str
    raised_at: datetime
    raised_department_code: str
    raised_by: str | None = Field(validation_alias="raised_by_username")
    closed_at: datetime | None
    committee_head: str | None
    committee_members: list[str] | None
    # Only on holds lifted before the committee's head signed them.
    movement_officer: str | None
    close_notes: str | None
    closed_by: str | None = Field(validation_alias="closed_by_username")


class HoldClose(BaseModel):
    """Lifting a hold: the head and the members of the case committee sign."""

    closed_at: AwareDatetime
    committee_head: str = Field(min_length=1, max_length=200)
    committee_members: list[str] = Field(min_length=1, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("committee_head")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("committee_head is empty")
        return value

    @field_validator("committee_members")
    @classmethod
    def names(cls, value: list[str]) -> list[str]:
        names = [name.strip() for name in value]
        if any(not name or len(name) > 200 for name in names):
            raise ValueError("each committee member needs a name of 1 to 200 characters")
        return names


class AgencyOut(ORMModel):
    code: str
    name: str
    name_ar: str


class AgencyReviewCreate(BaseModel):
    """An agency drew its sample; its decision comes later."""

    agency_code: str
    sampled_at: AwareDatetime
    notes: str | None = Field(default=None, max_length=2000)


class AgencyDecisionCreate(BaseModel):
    decision: AgencyDecision
    decided_at: AwareDatetime
    notes: str | None = Field(default=None, max_length=2000)


class AgencyReviewOut(ORMModel):
    id: int
    container_number: str
    agency: AgencyOut
    status: Literal["pending", "accepted", "rejected"]
    sampled_at: datetime
    decided_at: datetime | None
    notes: str | None
    sampled_by: str | None = Field(validation_alias="sampled_by_username")
    decided_by: str | None = Field(validation_alias="decided_by_username")


class StageVisitOut(BaseModel):
    stage_code: str
    stage_name: str
    department_code: str
    entered_at: datetime
    exited_at: datetime | None
    is_open: bool
    dwell_seconds: int
    # Recorded at exit; for an X-ray scan the endorsement, for a return
    # inspection what it found.
    outcome: str | None = None
    # A physical inspection visit that is a return after an X-ray endorsed
    # densities or suspicion; None for the first inspection.
    after_xray: XrayEndorsement | None = None
    # Usernames; empty for events from before logins and from the demo loader.
    entered_by: str | None = None
    exited_by: str | None = None


class StageTotalOut(BaseModel):
    stage_code: str
    stage_name: str
    total_seconds: int


class RouteStageOut(ORMModel):
    """A stage before or after the current one, and whose it is."""

    code: str
    name: str
    name_ar: str
    department: DepartmentOut


class TimelineOut(BaseModel):
    container_number: str
    lane: Lane | None
    started_at: datetime | None
    completed_at: datetime | None
    elapsed_seconds: int
    waiting_seconds: int
    current: list[StageVisitOut]
    # Before and after the stage it entered last; between stages, the stage it
    # left last and the one expected now. Null when there is none, and
    # expected_next also while it depends on a lane not assigned yet.
    came_from: RouteStageOut | None = None
    expected_next: RouteStageOut | None = None
    visits: list[StageVisitOut]
    stage_totals: list[StageTotalOut]
    # Endorsement of the latest X-ray scan, if the container was scanned.
    xray_endorsement: XrayEndorsement | None = None
    # Set while the container still has to go back to physical inspection
    # because of that endorsement; release waits for it.
    return_inspection_pending: XrayEndorsement | None = None
    holds: list[HoldOut] = []
    agency_reviews: list[AgencyReviewOut] = []
    as_of: datetime


class BoardStageOut(BaseModel):
    stage_code: str
    stage_name: str
    stage_name_ar: str
    target_minutes: int | None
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
    # In physical inspection: the X-ray endorsement that sent it back, if
    # this is a return after X-ray rather than the first inspection.
    after_xray: XrayEndorsement | None = None
    open_hold: bool = False
    # The stage it was in before this one, and the one expected after it.
    came_from: RouteStageOut | None = None
    expected_next: RouteStageOut | None = None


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
    target_minutes: int | None


class AlertSummaryOut(BaseModel):
    """Open alerts right now."""

    open: int
    stage_over_target: int
    free_storage_ending: int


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
    target_minutes: int | None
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


class KpiAgencyOut(BaseModel):
    agency_code: str
    agency_name: str
    agency_name_ar: str
    # From the sample to the decision, for reviews decided in the period.
    reviews: KpiSummaryOut
    # Reviews waiting for this agency's decision right now.
    pending_now: int


class KpiXrayHitsOut(BaseModel):
    """Return inspections after one X-ray endorsement that ended in the period."""

    endorsement: XrayEndorsement
    # Returns whose result was recorded, and those of them that found a violation.
    checked: int
    violations: int
    # violations / checked; null when nothing was checked.
    rate: float | None
    # Returns from before a result was required. Not part of the rate.
    without_result: int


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
    agencies: list[KpiAgencyOut]
    xray_hits: list[KpiXrayHitsOut]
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


class LoginFailureOut(ORMModel):
    id: int
    occurred_at: datetime
    username: str | None = Field(description="null when no account has the username that was typed")
    client_address: str | None = Field(description="IPv4 address, or IPv6 /64 network")


class AuditEntryOut(ORMModel):
    id: int
    created_at: datetime
    username: str | None
    action: str
    entity_type: str
    entity_key: str
    changes: dict
