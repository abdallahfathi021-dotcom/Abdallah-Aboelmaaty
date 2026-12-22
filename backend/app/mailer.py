"""Sending email over SMTP, with failures sorted by what may be done next.

An alert must be emailed at most once, so the caller has to know whether a
failed email certainly was not delivered (``retry`` or ``refused``) or
whether it may have been (``unknown``), in which case it is never repeated.
"""

import smtplib
import ssl
from email.message import EmailMessage
from typing import Self

from app.config import Settings

TIMEOUT_SECONDS = 30


class MailError(Exception):
    """``reason`` holds no addresses, so it can be logged and stored."""

    def __init__(self, reason: str, *, connection_lost: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        # Nothing more can be sent over this connection.
        self.connection_lost = connection_lost


class MailRetry(MailError):
    """Not delivered; trying again later may work."""


class MailRefused(MailError):
    """Not delivered, and trying again will not help."""


class MailUnknown(MailError):
    """The connection broke while sending; the email may have been delivered."""


def _classify(error: Exception) -> MailError:
    name = type(error).__name__
    code: int | None = None
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        # One recipient per email, so there is one answer.
        code = next(iter(error.recipients.values()))[0]
    elif isinstance(error, smtplib.SMTPResponseException):
        code = error.smtp_code
    if code is not None:
        reason = f"{name} {code}"
        if 500 <= code < 600:
            return MailRefused(reason)
        # 421: the server is closing the connection.
        return MailRetry(reason, connection_lost=code == 421)
    if isinstance(error, smtplib.SMTPNotSupportedError):
        return MailRefused(name)
    return MailUnknown(name, connection_lost=True)


class Mailer:
    """An SMTP connection, used as a context manager.

    Entering connects and signs in, and raises ``MailRetry`` if that fails:
    nothing has been sent by then.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._smtp: smtplib.SMTP | None = None

    def __enter__(self) -> Self:
        s = self._settings
        smtp: smtplib.SMTP | None = None
        try:
            if s.smtp_security == "tls":
                smtp = smtplib.SMTP_SSL(
                    s.smtp_host,
                    s.smtp_port,
                    timeout=TIMEOUT_SECONDS,
                    context=ssl.create_default_context(),
                )
            else:
                smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=TIMEOUT_SECONDS)
            if s.smtp_security == "starttls":
                smtp.starttls(context=ssl.create_default_context())
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
        except OSError as error:  # SMTPException is an OSError too
            if smtp is not None:
                smtp.close()
            raise MailRetry(type(error).__name__, connection_lost=True) from error
        self._smtp = smtp
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self._smtp is None:
            return
        try:
            self._smtp.quit()
        except OSError:
            self._smtp.close()

    @property
    def sender(self) -> str:
        return self._settings.smtp_from or ""

    def send(self, message: EmailMessage) -> None:
        """Send to the one address in ``To``. Raises a ``MailError`` on failure."""
        assert self._smtp is not None, "use the mailer in a with block"
        try:
            self._smtp.send_message(message)
        except OSError as error:
            raise _classify(error) from error
