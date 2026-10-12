"""DEV-ONLY outbox adapter (P1-T09 acceptance 4; SEC-OPS-01).

Records messages in memory. Allowed only in ``development`` and ``test`` (settings refuse
``EMAIL_ADAPTER=outbox`` elsewhere, and the constructor refuses again). In ``development`` the
link is logged ONCE at INFO (field ``dev_link``) so a developer can finish the flow without SMTP;
in every other environment it is never logged.
"""

from __future__ import annotations

import logging
from typing import Final

from app.email.port import EmailMessage
from app.platform.logging import DEV_LINK_EVENT, log_event

logger = logging.getLogger("app.email")
ALLOWED_ENVS: Final = frozenset({"development", "test"})


class OutboxRefused(RuntimeError):
    pass


class OutboxSender:
    def __init__(self, app_env: str) -> None:
        if app_env not in ALLOWED_ENVS:
            raise OutboxRefused("the outbox email adapter is DEV-ONLY")
        self.app_env = app_env
        self.messages: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> None:
        self.messages.append(message)
        if self.app_env == "development" and message.link:
            logger.info(DEV_LINK_EVENT, extra={"event": DEV_LINK_EVENT, "dev_link": message.link})
        else:
            log_event(logger, logging.INFO, "email.outbox_recorded")
