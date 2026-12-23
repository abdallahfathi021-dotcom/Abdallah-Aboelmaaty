"""Alert emails: who gets one, what it says, and never twice.

Uses a fake mail server object; test_mailer.py covers real SMTP. All
addresses are synthetic.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.alert_job import run_check
from app.alerts import StoragePolicy
from app.mailer import MailRefused, MailRetry, MailUnknown
from app.models import AlertDelivery
from app.notify import deliver_pending
from tests.helpers import create_container, create_shipment, record, set_lane

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
H = timedelta(hours=1)
D = timedelta(days=1)
CAIRO = ZoneInfo("Africa/Cairo")
STORAGE = StoragePolicy(free_days=3, warning_days=1)


class FakeMailer:
    """Collects messages. ``errors`` maps an address to the error it gets."""

    sender = "alerts@port.example.com"

    def __init__(self):
        self.messages = []
        self.errors = {}
        self.down = False
        self.on_send = None

    def __enter__(self):
        if self.down:
            raise MailRetry("ConnectionRefusedError", connection_lost=True)
        return self

    def __exit__(self, *exc_info):
        return None

    def send(self, message):
        if self.on_send:
            self.on_send()
        if message["To"] in self.errors:
            raise self.errors[message["To"]]
        self.messages.append(message)

    @property
    def to(self):
        return [m["To"] for m in self.messages]


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def deliver(session, mailer):
    return lambda now: deliver_pending(session, now, lambda: mailer, CAIRO)


def set_contacts(client, department, **emails):
    response = client.patch(f"/departments/{department}/contacts", json=emails)
    assert response.status_code == 200, response.text


def red_container(client) -> str:
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    return create_container(client, shipment_id=shipment["id"])["number"]


def slow_inspection(client) -> str:
    """A container that entered physical inspection at T0, with a 4 hour target."""
    number = red_container(client)
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    assert record(client, number, "physical_inspection", "enter", T0).is_success
    return number


def statuses(session) -> dict[str, str]:
    session.expire_all()
    return {d.audience.value: d.status.value for d in session.scalars(select(AlertDelivery))}


def test_new_alert_is_emailed_once_to_the_department_and_its_supervisor(
    client, session, mailer, deliver
):
    set_contacts(
        client,
        "customs_inspection",
        alert_email="inspection@example.com",
        supervisor_email="inspection-lead@example.com",
    )
    set_contacts(client, "customs_xray", alert_email="xray@example.com")
    number = slow_inspection(client)

    run_check(session, T0 + 5 * H, None, email=True)
    result = deliver(T0 + 5 * H)
    # A slow inspection is never sent to the X-ray unit.
    assert mailer.to == ["inspection@example.com", "inspection-lead@example.com"]
    assert (result.sent, result.emails) == (2, 2)
    assert statuses(session) == {"department": "sent", "supervisor": "sent"}

    body = mailer.messages[0].get_content()
    # 08:00 UTC is 10:00 in Cairo in March.
    assert (
        f'Container {number}: in stage "Physical inspection and sampling" since '
        "2026-03-01 10:00, over the 4 h target since 2026-03-01 14:00."
    ) in body
    assert f"الحاوية {number}: في مرحلة" in body

    # Still open at the next checks: nothing more is sent.
    run_check(session, T0 + 6 * H, None, email=True)
    assert deliver(T0 + 6 * H).emails == 0
    assert len(mailer.messages) == 2


def test_inspection_then_xray_go_to_their_own_units(client, session, mailer, deliver):
    set_contacts(client, "customs_inspection", alert_email="inspection@example.com")
    set_contacts(client, "customs_xray", alert_email="xray@example.com")
    client.patch("/stages/xray_scan", json={"target_minutes": 60})
    number = slow_inspection(client)
    record(client, number, "physical_inspection", "exit", T0 + H)
    record(client, number, "xray_scan", "enter", T0 + 2 * H)
    run_check(session, T0 + 4 * H, None, email=True)
    deliver(T0 + 4 * H)
    assert mailer.to == ["xray@example.com"]


def test_alerts_of_one_check_share_an_email(client, session, mailer, deliver):
    # One person may hold both addresses; the alert is still listed once.
    set_contacts(
        client,
        "customs_inspection",
        alert_email="inspection@example.com",
        supervisor_email="Inspection@example.com",
    )
    numbers = [slow_inspection(client), slow_inspection(client)]
    run_check(session, T0 + 5 * H, None, email=True)
    result = deliver(T0 + 5 * H)
    (message,) = mailer.messages
    assert "New delay alerts: 2" in message["Subject"]
    for number in numbers:
        assert message.get_content().count(f"Container {number}") == 1
    assert (result.sent, result.emails) == (4, 1)


def test_free_storage_alert_also_goes_to_broker_and_importer(client, session, mailer, deliver):
    set_contacts(client, "terminal_operator", alert_email="terminal@example.com")
    shipment = create_shipment(client)
    for role in ("broker", "importer"):
        contact = {"name": f"Test {role}", "email": f"{role}@example.com"}
        client.put(f"/shipments/{shipment['id']}/contacts/{role}", json=contact)
    number = create_container(client, shipment_id=shipment["id"])["number"]
    client.patch("/stages/discharge_and_yard", json={"target_minutes": 600})
    record(client, number, "discharge_and_yard", "enter", T0)

    # The terminal's own stage target is not the broker's business.
    run_check(session, T0 + 11 * H, STORAGE, email=True)
    deliver(T0 + 11 * H)
    assert mailer.to == ["terminal@example.com"]

    mailer.messages.clear()
    run_check(session, T0 + 2 * D + H, STORAGE, email=True)
    deliver(T0 + 2 * D + H)
    assert sorted(mailer.to) == [
        "broker@example.com",
        "importer@example.com",
        "terminal@example.com",
    ]
    for message in mailer.messages:
        # Each gets their own copy, without the others' addresses.
        assert message.as_string().count("@example.com") == 1
        assert (
            f"Container {number}: free storage ends at 2026-03-04 10:00." in message.get_content()
        )


def test_storage_that_has_already_ended_says_so(client, session, mailer, deliver):
    set_contacts(client, "terminal_operator", alert_email="terminal@example.com")
    number = create_container(client)["number"]
    record(client, number, "discharge_and_yard", "enter", T0)
    run_check(session, T0 + 4 * D, STORAGE, email=True)
    deliver(T0 + 4 * D)
    body = mailer.messages[0].get_content()
    assert "free storage ended at" in body
    assert "انتهت فترة السماح" in body


def test_alerts_that_were_never_live_are_not_emailed(client, session, mailer, deliver):
    set_contacts(client, "customs_inspection", alert_email="inspection@example.com")
    run_check(session, T0, None, email=True)
    number = slow_inspection(client)
    record(client, number, "physical_inspection", "exit", T0 + 6 * H)
    assert run_check(session, T0 + 7 * H, None, email=True).missed == 1
    deliver(T0 + 7 * H)
    assert mailer.messages == []


def test_no_backlog_when_email_or_an_address_is_set_up_later(client, session, mailer, deliver):
    slow_inspection(client)
    run_check(session, T0 + 5 * H, None)  # email off
    set_contacts(client, "customs_inspection", alert_email="inspection@example.com")
    run_check(session, T0 + 6 * H, None, email=True)
    deliver(T0 + 6 * H)
    assert mailer.messages == []


def test_mail_server_down_is_retried_while_the_alert_is_open(client, session, mailer, deliver):
    set_contacts(
        client,
        "customs_inspection",
        alert_email="inspection@example.com",
        supervisor_email="lead@example.com",
    )
    number = slow_inspection(client)
    run_check(session, T0 + 5 * H, None, email=True)
    mailer.down = True
    assert deliver(T0 + 5 * H).retry == 2
    mailer.down = False
    # The supervisor's address was removed in the meantime.
    set_contacts(client, "customs_inspection", supervisor_email=None)
    result = deliver(T0 + 6 * H)
    assert (result.sent, result.skipped) == (1, 1)
    assert mailer.to == ["inspection@example.com"]
    assert statuses(session) == {"department": "sent", "supervisor": "skipped"}
    assert number in mailer.messages[0].get_content()


def test_alert_that_closed_before_it_could_be_sent_is_skipped(client, session, mailer, deliver):
    set_contacts(client, "customs_inspection", alert_email="inspection@example.com")
    number = slow_inspection(client)
    run_check(session, T0 + 5 * H, None, email=True)
    mailer.down = True
    deliver(T0 + 5 * H)
    record(client, number, "physical_inspection", "exit", T0 + 6 * H)
    run_check(session, T0 + 7 * H, None, email=True)
    mailer.down = False
    assert deliver(T0 + 7 * H).skipped == 1
    assert mailer.messages == []


def test_refused_address_does_not_stop_the_others(client, session, mailer, deliver):
    set_contacts(
        client,
        "customs_inspection",
        alert_email="gone@example.com",
        supervisor_email="lead@example.com",
    )
    slow_inspection(client)
    mailer.errors["gone@example.com"] = MailRefused("SMTPRecipientsRefused 550")
    run_check(session, T0 + 5 * H, None, email=True)
    result = deliver(T0 + 5 * H)
    assert (result.sent, result.failed) == (1, 1)
    assert statuses(session) == {"department": "failed", "supervisor": "sent"}
    # Refused for good: not tried again.
    mailer.errors.clear()
    assert deliver(T0 + 6 * H).emails == 0


def test_temporary_refusal_is_tried_again(client, session, mailer, deliver):
    set_contacts(client, "customs_inspection", alert_email="busy@example.com")
    slow_inspection(client)
    mailer.errors["busy@example.com"] = MailRetry("SMTPRecipientsRefused 451")
    run_check(session, T0 + 5 * H, None, email=True)
    assert deliver(T0 + 5 * H).retry == 1
    mailer.errors.clear()
    assert deliver(T0 + 6 * H).sent == 1
    session.expire_all()
    (delivery,) = session.scalars(select(AlertDelivery))
    assert (delivery.attempts, delivery.last_error) == (2, None)


def test_email_that_may_have_arrived_is_never_repeated(client, session, mailer, deliver):
    set_contacts(
        client,
        "customs_inspection",
        alert_email="inspection@example.com",
        supervisor_email="lead@example.com",
    )
    slow_inspection(client)
    mailer.errors["inspection@example.com"] = MailUnknown("TimeoutError", connection_lost=True)
    run_check(session, T0 + 5 * H, None, email=True)
    # The connection is gone, so the supervisor's email waits for the next run.
    result = deliver(T0 + 5 * H)
    assert (result.failed, result.retry, result.sent) == (1, 1, 0)
    mailer.errors.clear()
    deliver(T0 + 6 * H)
    assert mailer.to == ["lead@example.com"]
    assert statuses(session) == {"department": "unknown", "supervisor": "sent"}


def test_crash_while_sending_does_not_repeat_the_email(client, session, mailer, deliver):
    set_contacts(client, "customs_inspection", alert_email="inspection@example.com")
    slow_inspection(client)
    run_check(session, T0 + 5 * H, None, email=True)

    def crash():
        raise KeyboardInterrupt

    mailer.on_send = crash
    with pytest.raises(KeyboardInterrupt):
        deliver(T0 + 5 * H)
    mailer.on_send = None
    assert statuses(session) == {"department": "sending"}
    assert deliver(T0 + 6 * H).emails == 0


def test_run_that_overlaps_another_does_not_send_twice(client, session, mailer, deliver):
    set_contacts(client, "customs_inspection", alert_email="inspection@example.com")
    slow_inspection(client)
    run_check(session, T0 + 5 * H, None, email=True)

    def second_run():
        mailer.on_send = None
        assert deliver(T0 + 5 * H).emails == 0

    mailer.on_send = second_run
    assert deliver(T0 + 5 * H).emails == 1
    assert len(mailer.messages) == 1
