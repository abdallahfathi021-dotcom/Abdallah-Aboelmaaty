"""Mailer against a real SMTP server on localhost. Nothing leaves the machine."""

import socket
from email import message_from_bytes, policy
from email.message import EmailMessage

import pytest
from aiosmtpd.controller import Controller
from pydantic import ValidationError

from app.config import Settings
from app.mailer import Mailer, MailRefused, MailRetry, MailUnknown


class Handler:
    """Accepts mail, except to addresses that ask for a particular failure."""

    def __init__(self):
        self.received = []

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if address.startswith("gone@"):
            return "550 no such mailbox"
        if address.startswith("busy@"):
            return "451 try again later"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        if envelope.rcpt_tos[0].startswith("cut@"):
            # The server got the whole email, but its answer never arrives.
            server.transport.abort()
            return "250 OK"
        self.received.append(envelope)
        return "250 OK"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def settings(port: int, **overrides) -> Settings:
    values = {"smtp_security": "none", "smtp_from": "alerts@port.example.com"} | overrides
    return Settings(_env_file=None, smtp_host="127.0.0.1", smtp_port=port, **values)


@pytest.fixture
def server():
    controller = Controller(Handler(), hostname="127.0.0.1", port=free_port())
    controller.start()
    yield controller
    controller.stop()


def message(to: str) -> EmailMessage:
    m = EmailMessage()
    m["From"] = "alerts@port.example.com"
    m["To"] = to
    m["Subject"] = "تنبيه | Alert"
    m.set_content("الحاوية ZZZU0000010\n")
    return m


def test_arabic_email_arrives_intact(server):
    with Mailer(settings(server.port)) as mailer:
        mailer.send(message("xray@example.com"))
    (envelope,) = server.handler.received
    assert envelope.rcpt_tos == ["xray@example.com"]
    received = message_from_bytes(envelope.content, policy=policy.default)
    assert received["Subject"] == "تنبيه | Alert"
    assert received.get_content().strip() == "الحاوية ZZZU0000010"


def test_refusals_leave_the_connection_usable(server):
    with Mailer(settings(server.port)) as mailer:
        with pytest.raises(MailRefused) as refused:
            mailer.send(message("gone@example.com"))
        with pytest.raises(MailRetry) as retry:
            mailer.send(message("busy@example.com"))
        mailer.send(message("xray@example.com"))
    assert refused.value.reason == "SMTPRecipientsRefused 550"
    assert retry.value.reason == "SMTPRecipientsRefused 451"
    assert not retry.value.connection_lost
    assert len(server.handler.received) == 1


def test_connection_cut_after_the_data_is_unknown(server):
    with Mailer(settings(server.port)) as mailer, pytest.raises(MailUnknown) as error:
        mailer.send(message("cut@example.com"))
    assert error.value.connection_lost


def test_server_down_can_be_retried():
    with pytest.raises(MailRetry), Mailer(settings(free_port())):
        pass


def test_no_fallback_to_an_unencrypted_connection(server):
    # This server does not offer STARTTLS.
    with pytest.raises(MailRetry), Mailer(settings(server.port, smtp_security="starttls")):
        pass
    assert server.handler.received == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"smtp_from": None},
        {"smtp_security": "starttls", "smtp_username": "alerts"},
        {"smtp_username": "alerts", "smtp_password": "test-only"},  # no encryption
    ],
)
def test_incomplete_mail_settings_are_refused(overrides):
    with pytest.raises(ValidationError):
        settings(25, **overrides)


def test_email_is_off_without_a_host():
    assert not Settings(_env_file=None).email_enabled
    assert not Settings(_env_file=None, smtp_host="").email_enabled
