"""Emailing newly opened delay alerts to the people who can act on them.

* Every alert goes to the owning department's mailbox and its supervisor. A
  slow physical inspection is sent to the inspection unit and a slow X-ray
  scan to the X-ray unit, never to each other.
* A free-storage alert also goes to the shipment's broker and importer, if
  they are recorded.

``queue_deliveries`` writes one ``AlertDelivery`` per alert and audience when
the alert opens; ``deliver_pending`` sends them, one email per address with
all its new alerts. The address is looked up at that moment, so a correction
or a removal takes effect on emails still waiting.
"""

import logging
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from typing import Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload, selectinload

from app.durations import arabic_duration, english_duration
from app.mailer import MailError, MailRefused, MailRetry
from app.models import (
    Alert,
    AlertAudience,
    AlertDelivery,
    AlertKind,
    Container,
    DeliveryStatus,
    Shipment,
)

log = logging.getLogger(__name__)


class MailSender(Protocol):
    @property
    def sender(self) -> str: ...

    def send(self, message: EmailMessage) -> None: ...


@dataclass(frozen=True)
class AlertLine:
    """What an email says about one alert."""

    alert_id: int
    kind: AlertKind
    container_number: str
    stage_name: str
    stage_name_ar: str
    visit_entered_at: datetime
    due_at: datetime
    target_minutes: int | None


@dataclass
class DeliveryResult:
    """Counts of deliveries (one per alert and audience), and of emails sent."""

    sent: int = 0
    emails: int = 0
    retry: int = 0
    failed: int = 0
    skipped: int = 0


def recipients(alert: Alert) -> dict[AlertAudience, str]:
    """The address of each audience this alert has one for."""
    found = {
        AlertAudience.DEPARTMENT: alert.department.alert_email,
        AlertAudience.SUPERVISOR: alert.department.supervisor_email,
    }
    shipment = alert.container.shipment
    if alert.kind is AlertKind.FREE_STORAGE_ENDING and shipment is not None:
        for contact in shipment.contacts:
            found[AlertAudience(contact.role.value)] = contact.email
    return {audience: email for audience, email in found.items() if email}


def _with_recipients(query):
    contacts = (
        joinedload(AlertDelivery.alert)
        .joinedload(Alert.container)
        .joinedload(Container.shipment)
        .selectinload(Shipment.contacts)
    )
    return query.options(
        contacts,
        joinedload(AlertDelivery.alert).joinedload(Alert.department),
        joinedload(AlertDelivery.alert).joinedload(Alert.stage),
    )


def queue_deliveries(session: Session, opened: Iterable[Alert]) -> None:
    """Queue the emails for alerts that were just opened, without committing.

    An audience with no address yet gets nothing, now or later: filling in an
    address does not send a backlog of old alerts.
    """
    ids = [alert.id for alert in opened]
    if not ids:
        return
    alerts = session.scalars(
        select(Alert)
        .where(Alert.id.in_(ids))
        .options(
            joinedload(Alert.department),
            selectinload(Alert.container)
            .selectinload(Container.shipment)
            .selectinload(Shipment.contacts),
        )
        .order_by(Alert.id)
    )
    for alert in alerts:
        for audience in recipients(alert):
            session.add(AlertDelivery(alert_id=alert.id, audience=audience))
    session.flush()


def deliver_pending(
    session: Session,
    now: datetime,
    open_mailer: Callable[[], AbstractContextManager[MailSender]],
    tz: ZoneInfo,
) -> DeliveryResult:
    """Send every pending delivery whose alert is still open."""
    result = DeliveryResult()
    query = _with_recipients(
        select(AlertDelivery)
        .where(AlertDelivery.status == DeliveryStatus.PENDING)
        .order_by(AlertDelivery.id)
    )
    # One email per address, however many audiences share it.
    groups: dict[str, tuple[str, dict[int, AlertLine]]] = {}
    skipped: list[int] = []
    for delivery in session.scalars(query):
        alert = delivery.alert
        address = recipients(alert).get(delivery.audience)
        if alert.closed_at is not None or address is None:
            skipped.append(delivery.id)
            continue
        _, lines = groups.setdefault(address.casefold(), (address, {}))
        lines[delivery.id] = AlertLine(
            alert_id=alert.id,
            kind=alert.kind,
            container_number=alert.container.number,
            stage_name=alert.stage.name,
            stage_name_ar=alert.stage.name_ar,
            visit_entered_at=alert.visit_entered_at,
            due_at=alert.due_at,
            target_minutes=alert.target_minutes,
        )
    result.skipped = len(_move(session, skipped, DeliveryStatus.SKIPPED, updated_at=now))
    session.commit()
    if not groups:
        return result

    waiting = sum(len(lines) for _, lines in groups.values())
    try:
        with open_mailer() as mailer:
            for address, lines in groups.values():
                # Committed before sending, so no other run, and no run after
                # a crash, can send these again.
                claimed = _move(
                    session,
                    list(lines),
                    DeliveryStatus.SENDING,
                    updated_at=now,
                    attempts=AlertDelivery.attempts + 1,
                )
                session.commit()
                waiting -= len(lines)
                if not claimed:
                    continue
                message = compose([lines[i] for i in claimed], mailer.sender, address, now, tz)
                if not _send(session, mailer, message, claimed, result):
                    break
    except MailRetry as error:
        # Could not connect or sign in: nothing was claimed.
        log.warning("alert email: mail server not available (%s)", error.reason)
    result.retry += waiting
    return result


def _send(
    session: Session,
    mailer: MailSender,
    message: EmailMessage,
    claimed: list[int],
    result: DeliveryResult,
) -> bool:
    """Send one email and record the outcome. False if the connection is gone."""
    try:
        mailer.send(message)
    except MailError as error:
        if isinstance(error, MailRetry):
            status = DeliveryStatus.PENDING
            result.retry += len(claimed)
        else:
            refused = isinstance(error, MailRefused)
            status = DeliveryStatus.FAILED if refused else DeliveryStatus.UNKNOWN
            result.failed += len(claimed)
        # By id, not by address: addresses are personal data.
        log.warning("alert email: %s, deliveries %s now %s", error.reason, claimed, status.value)
        _move(
            session, claimed, status, expected=DeliveryStatus.SENDING, last_error=error.reason[:100]
        )
        session.commit()
        return not error.connection_lost
    _move(
        session,
        claimed,
        DeliveryStatus.SENT,
        expected=DeliveryStatus.SENDING,
        last_error=None,
    )
    session.commit()
    result.sent += len(claimed)
    result.emails += 1
    return True


def _move(
    session: Session,
    ids: list[int],
    status: DeliveryStatus,
    *,
    expected: DeliveryStatus = DeliveryStatus.PENDING,
    **values: object,
) -> list[int]:
    """Move deliveries from ``expected`` to ``status``; returns the ones moved."""
    if not ids:
        return []
    return sorted(
        session.scalars(
            update(AlertDelivery)
            .where(AlertDelivery.id.in_(ids), AlertDelivery.status == expected)
            .values(status=status, **values)
            .returning(AlertDelivery.id),
            execution_options={"synchronize_session": False},
        )
    )


def compose(
    lines: Iterable[AlertLine], sender: str, address: str, now: datetime, tz: ZoneInfo
) -> EmailMessage:
    """One plain-text email, in Arabic and then English, with times at the port."""
    unique = sorted(
        {line.alert_id: line for line in lines}.values(), key=lambda a: (a.due_at, a.alert_id)
    )
    message = EmailMessage()
    message["From"] = sender
    message["To"] = address
    message["Subject"] = f"تنبيهات تأخير جديدة: {len(unique)} | New delay alerts: {len(unique)}"
    message["Date"] = format_datetime(now.astimezone(UTC))
    message["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2] or "localhost")
    # Tells vacation responders not to answer.
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(
        "\n".join(
            [
                "تنبيهات تأخير جديدة:",
                *(f"- {_arabic(line, now, tz)}" for line in unique),
                f"الأوقات بتوقيت الميناء ({tz.key}).",
                "",
                "New delay alerts:",
                *(f"- {_english(line, now, tz)}" for line in unique),
                f"Times are in the port's time zone ({tz.key}).",
                "",
            ]
        )
    )
    return message


def _time(at: datetime, tz: ZoneInfo) -> str:
    return at.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def _arabic(line: AlertLine, now: datetime, tz: ZoneInfo) -> str:
    due = _time(line.due_at, tz)
    if line.kind is AlertKind.FREE_STORAGE_ENDING:
        verb = "انتهت" if line.due_at <= now else "تنتهي"
        return f"الحاوية {line.container_number}: {verb} فترة السماح المجانية للأرضيات في {due}."
    return (
        f"الحاوية {line.container_number}: في مرحلة «{line.stage_name_ar}» منذ "
        f"{_time(line.visit_entered_at, tz)}، وتجاوزت الحد المستهدف "
        f"({arabic_duration(line.target_minutes or 0)}) في {due}."
    )


def _english(line: AlertLine, now: datetime, tz: ZoneInfo) -> str:
    due = _time(line.due_at, tz)
    if line.kind is AlertKind.FREE_STORAGE_ENDING:
        verb = "ended" if line.due_at <= now else "ends"
        return f"Container {line.container_number}: free storage {verb} at {due}."
    return (
        f'Container {line.container_number}: in stage "{line.stage_name}" since '
        f"{_time(line.visit_entered_at, tz)}, over the "
        f"{english_duration(line.target_minutes or 0)} target since {due}."
    )
