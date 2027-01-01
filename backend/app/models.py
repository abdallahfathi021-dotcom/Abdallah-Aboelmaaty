"""Database model.

The heart of the system is the stage event log: every time a container enters
or leaves a stage, one ``StageEvent`` row is written. Everything else (current
stage, dwell time per stage, KPIs) is derived from that log.
"""

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Lane(enum.StrEnum):
    """Risk lane assigned to a declaration by customs risk management."""

    GREEN = "green"  # release after payment, no inspection
    BLUE = "blue"  # low risk, post-release audit
    YELLOW = "yellow"  # documentary review only
    RED = "red"  # physical inspection and X-ray


class EventType(enum.StrEnum):
    ENTER = "enter"
    EXIT = "exit"


class XrayEndorsement(enum.StrEnum):
    """What the X-ray specialist writes on the image, recorded on the scan's exit."""

    NO_NOTES = "no_notes"  # لا ملاحظات: clean image, the container continues
    DENSITIES = "densities"  # كثافات: unexplained dense areas, back to inspection
    SUSPICION = "suspicion"  # اشتباه: back to inspection, report and memo, hold

    @property
    def needs_return_inspection(self) -> bool:
        return self is not XrayEndorsement.NO_NOTES


class InspectionResult(enum.StrEnum):
    """What a return inspection after X-ray found, recorded on that visit's exit.

    A violation is anything found that breaks the declaration or the rules; a
    seizure report is not needed for it to count.
    """

    VIOLATION_FOUND = "violation_found"  # وُجدت مخالفة
    NO_VIOLATION_FOUND = "no_violation_found"  # لم توجد مخالفة


class HoldReason(enum.StrEnum):
    XRAY_SUSPICION = "xray_suspicion"


class AgencyDecision(enum.StrEnum):
    """What a regulatory agency decides about the goods it sampled."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"


class UserRole(enum.StrEnum):
    """What a user account may do."""

    DEPARTMENT = "department"  # records events for its own department's stages
    COMMITTEE = "committee"  # lifts X-ray suspicion holds, for the case committee
    SUPERVISOR = "supervisor"  # sees every alert and the KPI reports
    ADMIN = "admin"  # manages users, stages and targets


class AlertKind(enum.StrEnum):
    STAGE_OVER_TARGET = "stage_over_target"
    FREE_STORAGE_ENDING = "free_storage_ending"


class ContactRole(enum.StrEnum):
    """Who acts for a shipment outside the port's own departments."""

    BROKER = "broker"  # المخلص الجمركي
    IMPORTER = "importer"  # المستورد


class AlertAudience(enum.StrEnum):
    """Who an alert email goes to, as a role; the address is looked up when sending."""

    DEPARTMENT = "department"
    SUPERVISOR = "supervisor"
    BROKER = "broker"
    IMPORTER = "importer"


class DeliveryStatus(enum.StrEnum):
    PENDING = "pending"  # waiting to be sent, or to be tried again
    SENDING = "sending"  # handed to the mail server; stays so if the job dies here
    SENT = "sent"
    FAILED = "failed"  # the mail server refused it for good
    UNKNOWN = "unknown"  # the connection broke mid-send, so it may have arrived
    SKIPPED = "skipped"  # the alert closed, or the address was removed, first


def _enum(enum_cls: type[enum.Enum], name: str) -> Enum:
    # Store the lowercase values, not the Python member names.
    return Enum(enum_cls, name=name, values_callable=lambda e: [m.value for m in e])


class Department(Base):
    """A body or unit that owns one or more stages (customs X-ray, terminal, ...)."""

    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    name_ar: Mapped[str] = mapped_column(String(200))

    # Where delay alerts are emailed: the department's shared mailbox and its
    # supervisor. Admins only, never part of the public department list.
    alert_email: Mapped[str | None] = mapped_column(String(254))
    supervisor_email: Mapped[str | None] = mapped_column(String(254))

    stages: Mapped[list["Stage"]] = relationship(back_populates="department")


class Stage(Base):
    """One step of the container path, in the order it normally happens."""

    __tablename__ = "stages"
    __table_args__ = (
        CheckConstraint(
            "target_minutes IS NULL OR target_minutes > 0", name="target_minutes_positive"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    sequence: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(200))
    name_ar: Mapped[str] = mapped_column(String(200))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    # Target time a container should spend in this stage, in minutes, set per
    # port with PATCH /stages/{code}. Empty until there are real measurements; a stage
    # without a target never raises an over-target alert.
    target_minutes: Mapped[int | None] = mapped_column(Integer)
    # Stages such as physical inspection and X-ray only apply to the red lane.
    red_lane_only: Mapped[bool] = mapped_column(Boolean, default=False)

    department: Mapped[Department] = relationship(back_populates="stages")


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[int] = mapped_column(primary_key=True)
    acid: Mapped[str | None] = mapped_column(String(50), unique=True)
    bill_of_lading: Mapped[str] = mapped_column(String(50), unique=True)
    vessel_name: Mapped[str | None] = mapped_column(String(200))
    expected_arrival_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actual_arrival_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    containers: Mapped[list["Container"]] = relationship(back_populates="shipment")
    declarations: Mapped[list["Declaration"]] = relationship(back_populates="shipment")
    contacts: Mapped[list["ShipmentContact"]] = relationship(back_populates="shipment")


class ShipmentContact(Base):
    """The broker or importer to warn when a shipment's free storage is ending.

    Personal data: only what is needed to send that email, shown only to
    signed-in users, and deleted for good when removed. Synthetic in tests
    and demo data.
    """

    __tablename__ = "shipment_contacts"
    __table_args__ = (UniqueConstraint("shipment_id", "role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"))
    role: Mapped[ContactRole] = mapped_column(_enum(ContactRole, "contact_role"))
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254))

    shipment: Mapped[Shipment] = relationship(back_populates="contacts")


class Declaration(Base):
    """Customs declaration lodged for a shipment."""

    __tablename__ = "declarations"
    __table_args__ = (CheckConstraint("declared_value >= 0", name="declared_value_non_negative"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    number: Mapped[str] = mapped_column(String(50), unique=True)
    hs_code: Mapped[str | None] = mapped_column(String(20))
    declared_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    lane: Mapped[Lane | None] = mapped_column(_enum(Lane, "lane"))
    lodged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    shipment: Mapped[Shipment] = relationship(back_populates="declarations")


class Container(Base):
    __tablename__ = "containers"
    __table_args__ = (CheckConstraint("package_count >= 0", name="package_count_non_negative"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # ISO 6346 container number, e.g. "CSQU3054383".
    number: Mapped[str] = mapped_column(String(11), unique=True)
    size_type: Mapped[str | None] = mapped_column(String(4))  # ISO size/type code, e.g. "45G1"
    seal_number: Mapped[str | None] = mapped_column(String(50))
    package_count: Mapped[int | None] = mapped_column(Integer)
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    shipment: Mapped[Shipment | None] = relationship(back_populates="containers")
    events: Mapped[list["StageEvent"]] = relationship(
        back_populates="container", order_by="StageEvent.occurred_at"
    )


class StageEvent(Base):
    """A container entering or leaving a stage at a given moment."""

    __tablename__ = "stage_events"
    __table_args__ = (
        # Finds the latest event of a container in a stage without reading the
        # table (to keep open_stage_visits in step); also serves lookups by
        # stage alone.
        Index(
            "ix_stage_events_stage_container_time",
            "stage_id",
            "container_id",
            "occurred_at",
            "id",
            postgresql_include=["event_type"],
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    container_id: Mapped[int] = mapped_column(ForeignKey("containers.id"), index=True)
    stage_id: Mapped[int] = mapped_column(ForeignKey("stages.id"))
    event_type: Mapped[EventType] = mapped_column(_enum(EventType, "event_type"))
    # When it happened in the port, as reported by the department.
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # When it was written to this system. Indexed so the alert check can find
    # events recorded since its previous run.
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    outcome: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    # The user who recorded it. Empty for events written before logins
    # existed, and for the synthetic demo loader.
    recorded_by_id: Mapped[int | None] = mapped_column(
        "recorded_by", ForeignKey("users.id"), index=True
    )

    container: Mapped[Container] = relationship(back_populates="events")
    stage: Mapped[Stage] = relationship()
    recorded_by: Mapped["User | None"] = relationship()

    @property
    def recorded_by_username(self) -> str | None:
        return self.recorded_by.username if self.recorded_by else None

    @property
    def stage_code(self) -> str:
        return self.stage.code

    @property
    def department_code(self) -> str:
        return self.stage.department.code


class OpenStageVisit(Base):
    """A container that is in a stage right now: its latest event there is an enter.

    A copy of what the event log says, so that the department boards read only
    what is in the port now and not years of finished visits. Never written by
    the application: a trigger on ``stage_events`` (migration 0015) updates it
    in the transaction that records the event. ``app.open_visits`` checks it.
    """

    __tablename__ = "open_stage_visits"

    stage_id: Mapped[int] = mapped_column(ForeignKey("stages.id"), primary_key=True)
    container_id: Mapped[int] = mapped_column(ForeignKey("containers.id"), primary_key=True)
    # The enter event that began the visit, and its time.
    event_id: Mapped[int] = mapped_column(
        ForeignKey("stage_events.id", ondelete="CASCADE"), unique=True
    )
    entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Alert(Base):
    """A delay the owning department should know about.

    Written by the periodic alert check (``python -m app.alert_job``). An
    alert is open while ``closed_at`` is empty; at most one alert of a kind is
    open per container and stage.
    """

    __tablename__ = "alerts"
    __table_args__ = (
        Index(
            "uq_alerts_open",
            "kind",
            "container_id",
            "stage_id",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[AlertKind] = mapped_column(_enum(AlertKind, "alert_kind"))
    container_id: Mapped[int] = mapped_column(ForeignKey("containers.id"), index=True)
    stage_id: Mapped[int] = mapped_column(ForeignKey("stages.id"))
    # Copied from the stage when the alert opens, so history keeps the
    # department that owned the delay at the time.
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), index=True)
    # Entry into the stage (or the yard, for storage) the alert is about.
    visit_entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Target deadline, or the end of the free storage period.
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str | None] = mapped_column(String(30))
    # The stage target in force when the alert opened (over-target alerts only).
    target_minutes: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    container: Mapped[Container] = relationship()
    stage: Mapped[Stage] = relationship()
    department: Mapped[Department] = relationship()


class AlertDelivery(Base):
    """One alert to be emailed to one audience, at most once.

    Written in the same transaction that opens the alert. Only ``pending``
    rows are ever sent, and a row leaves that state before the email is handed
    to the mail server, so a crash can lose an email but never repeat one.
    The address itself is not copied here.
    """

    __tablename__ = "alert_deliveries"
    __table_args__ = (
        UniqueConstraint("alert_id", "audience"),
        Index("ix_alert_deliveries_pending", "id", postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"))
    audience: Mapped[AlertAudience] = mapped_column(_enum(AlertAudience, "alert_audience"))
    status: Mapped[DeliveryStatus] = mapped_column(
        _enum(DeliveryStatus, "delivery_status"), default=DeliveryStatus.PENDING
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # Error type and SMTP code only: server texts often repeat the address.
    last_error: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # When the last attempt began, or when it was skipped.
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    alert: Mapped[Alert] = relationship()


class AlertCheck(Base):
    """One run of the periodic alert check.

    The next run reads the latest row to know which stage exits are new to
    it: a delay that started and ended between two runs is then stored as an
    alert that is already closed.
    """

    __tablename__ = "alert_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The moment the run checked the event log at (``now`` of the run).
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # When the run happened by the database clock, to compare with
    # ``StageEvent.recorded_at`` for events recorded late.
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    opened: Mapped[int] = mapped_column(Integer)
    closed: Mapped[int] = mapped_column(Integer)
    # Alerts stored already closed because no run saw them open.
    missed: Mapped[int] = mapped_column(Integer)


class Hold(Base):
    """Something that stops a container from being released until it is lifted.

    The first kind is an X-ray suspicion: the X-ray specialist endorses the
    image "suspicion", writes a report (محضر) and a suspicion memo (مذكرة
    اشتباه), and hands the case over to the movement officer (مأمور الحركة).
    The container is brought down in the yard and opened, and a committee
    formed for the case decides when the hold is lifted; its head and members
    sign. The movement officer has no part in lifting it. Release is refused while a hold is open.
    """

    __tablename__ = "holds"
    __table_args__ = (
        CheckConstraint(
            "(closed_at IS NULL) = (coalesce(committee_head, movement_officer) IS NULL)"
            " AND (closed_at IS NULL) = (committee_members IS NULL)",
            name="closed_with_signatures",
        ),
        CheckConstraint("closed_at IS NULL OR closed_at >= raised_at", name="closed_after_raised"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    container_id: Mapped[int] = mapped_column(ForeignKey("containers.id"), index=True)
    reason: Mapped[HoldReason] = mapped_column(_enum(HoldReason, "hold_reason"))
    report_number: Mapped[str] = mapped_column(String(50))
    memo_number: Mapped[str] = mapped_column(String(50))
    # The X-ray exit that raised it; its time is when the hold began.
    raised_by_event_id: Mapped[int] = mapped_column(ForeignKey("stage_events.id"), unique=True)
    raised_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Department that raised it (the X-ray unit), and the user who recorded it.
    raised_department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    raised_by_id: Mapped[int | None] = mapped_column("raised_by", ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Names as signed on the closing record. Free text, synthetic in tests and demo.
    committee_head: Mapped[str | None] = mapped_column(String(200))
    committee_members: Mapped[list[str] | None] = mapped_column(JSONB)
    # Only on holds lifted before migration 0016, when the movement officer
    # signed instead of the committee's head.
    movement_officer: Mapped[str | None] = mapped_column(String(200))
    close_notes: Mapped[str | None] = mapped_column(Text)
    closed_by_id: Mapped[int | None] = mapped_column("closed_by", ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    container: Mapped[Container] = relationship()
    raised_by_event: Mapped[StageEvent] = relationship()
    raised_department: Mapped[Department] = relationship()
    raised_by: Mapped["User | None"] = relationship(foreign_keys=[raised_by_id])
    closed_by: Mapped["User | None"] = relationship(foreign_keys=[closed_by_id])

    @property
    def is_open(self) -> bool:
        return self.closed_at is None

    @property
    def status(self) -> str:
        return "open" if self.is_open else "closed"

    @property
    def container_number(self) -> str:
        return self.container.number

    @property
    def raised_department_code(self) -> str:
        return self.raised_department.code

    @property
    def raised_by_username(self) -> str | None:
        return self.raised_by.username if self.raised_by else None

    @property
    def closed_by_username(self) -> str | None:
        return self.closed_by.username if self.closed_by else None


class Agency(Base):
    """A regulatory agency that can sample a container and accept or reject it.

    All of them work in the ``agency_review`` stage, at the same time. Which
    ones a container needs depends on the goods.
    """

    __tablename__ = "agencies"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    name_ar: Mapped[str] = mapped_column(String(200))


class AgencyReview(Base):
    """One agency's review of a container, from its sample to its decision.

    Reviews of different agencies run in parallel. An agency has at most one
    pending review per container; it can sample again after a decision, and
    its latest decision is the one that counts.
    """

    __tablename__ = "agency_reviews"
    __table_args__ = (
        CheckConstraint("(decided_at IS NULL) = (decision IS NULL)", name="decided_with_decision"),
        CheckConstraint(
            "decided_at IS NULL OR decided_at >= sampled_at", name="decided_after_sampled"
        ),
        Index(
            "uq_agency_reviews_pending",
            "container_id",
            "agency_id",
            unique=True,
            postgresql_where=text("decided_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    container_id: Mapped[int] = mapped_column(ForeignKey("containers.id"), index=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agencies.id"))
    sampled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Indexed for the KPI report, which counts reviews by when they were decided.
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    decision: Mapped[AgencyDecision | None] = mapped_column(
        _enum(AgencyDecision, "agency_decision")
    )
    notes: Mapped[str | None] = mapped_column(Text)
    # The users who recorded the sample and the decision; empty for demo data.
    sampled_by_id: Mapped[int | None] = mapped_column("sampled_by", ForeignKey("users.id"))
    decided_by_id: Mapped[int | None] = mapped_column("decided_by", ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    container: Mapped[Container] = relationship()
    agency: Mapped[Agency] = relationship()
    sampled_by: Mapped["User | None"] = relationship(foreign_keys=[sampled_by_id])
    decided_by: Mapped["User | None"] = relationship(foreign_keys=[decided_by_id])

    @property
    def is_pending(self) -> bool:
        return self.decided_at is None

    @property
    def status(self) -> str:
        return "pending" if self.decision is None else self.decision.value

    @property
    def container_number(self) -> str:
        return self.container.number

    @property
    def sampled_by_username(self) -> str | None:
        return self.sampled_by.username if self.sampled_by else None

    @property
    def decided_by_username(self) -> str | None:
        return self.decided_by.username if self.decided_by else None


class User(Base):
    """A person who signs in to record events or read reports.

    A department user belongs to exactly one department and may only record
    events for that department's stages. Supervisors and admins belong to
    none.
    """

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "(role = 'department') = (department_id IS NOT NULL)",
            name="department_matches_role",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    full_name: Mapped[str | None] = mapped_column(String(200))
    # scrypt hash with its parameters and salt, see app/auth.py. Never the password.
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[UserRole] = mapped_column(_enum(UserRole, "user_role"))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    department: Mapped[Department | None] = relationship()

    @property
    def department_code(self) -> str | None:
        return self.department.code if self.department else None


class AccessToken(Base):
    """A bearer token issued at login.

    Only a SHA-256 hash of the token is stored, so a copy of the database
    cannot be used to sign in. A token stops working when it expires, when it
    is revoked at logout, or when its user is deactivated.
    """

    __tablename__ = "access_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class LoginFailure(Base):
    """One failed login, see app/login_limits.py. Never holds the password.

    What was typed as the username is not stored either: it can be a password
    typed in the wrong field. An existing account is linked, and an unknown one
    is only known by a hash.
    """

    __tablename__ = "login_failures"
    __table_args__ = (
        Index("ix_login_failures_username_key_occurred_at", "username_key", "occurred_at"),
        Index("ix_login_failures_client_address_occurred_at", "client_address", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # SHA-256 of the username while the failure counts towards its limit, then
    # empty: after a successful login, for example.
    username_key: Mapped[str | None] = mapped_column(String(64))
    # Empty when there is no account with that username.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    # An IPv4 address, or an IPv6 /64 network.
    client_address: Mapped[str | None] = mapped_column(String(50))

    user: Mapped[User | None] = relationship()

    @property
    def username(self) -> str | None:
        return self.user.username if self.user else None


class AuditEntry(Base):
    """One change to reference data: a stage target, or a user account."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Who made the change. Empty when it was made from the command line.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(50))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_key: Mapped[str] = mapped_column(String(100))
    # {"field": {"old": ..., "new": ...}} for each field that changed.
    changes: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    user: Mapped[User | None] = relationship()

    @property
    def username(self) -> str | None:
        return self.user.username if self.user else None
