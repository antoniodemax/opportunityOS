"""``EMAIL_ADAPTER=disabled``: no email is ever sent (staging before B-04).

Settings allow it in development, test and staging and refuse it in production. The worker's
``send_email`` handler hands the message to this sender, which raises a permanent job error:
the job goes ``dead`` with ``last_error = EmailDisabled:EMAIL_DISABLED`` and its sealed secret
is cleared by the terminal transition. No socket is opened and nothing is logged about the
recipient. ``/meta/features.email`` is false, so the SPA can say that verification, reset and
deletion-status emails are not delivered in this environment.
"""

from __future__ import annotations

from app.email.port import EmailMessage
from app.queue.errors import PermanentJobError


class EmailDisabled(PermanentJobError):
    code = "EMAIL_DISABLED"


class DisabledSender:
    def __repr__(self) -> str:
        return "DisabledSender()"

    def send(self, message: EmailMessage) -> None:
        del message
        raise EmailDisabled("email delivery is disabled in this environment")
