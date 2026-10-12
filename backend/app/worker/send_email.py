"""``send_email`` handler (P1-T09 acceptance 5 and 5a; DATABASE_SCHEMA 6.1, N-1, M-1).

1. open the sealed secret with ``EMAIL_SEAL_PRIVATE_KEY`` and check its binding to this job
   (job id, template, ``user_id`` equal to ``payload.user_id`` or both NULL) and its age
   (SEC-DB-17, SEC-DB-26); a mismatch is a permanent failure (the job goes ``dead``; the
   terminal transition NULLs the ciphertext);
2. resolve the recipient through ``email_recipient_lookup`` (EXECUTE app_worker only) and apply
   the per-template eligibility rule; an absent or ineligible account ends the job
   ``succeeded`` with nothing sent (SEC-DB-21);
3. build the link in memory (token in the URL FRAGMENT, SEC-AUTH-11), send, audit nothing that
   contains the link.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.email.port import EmailMessage, EmailSender
from app.email.seal import SealError, open_sealed
from app.platform.logging import log_event
from app.queue.errors import PermanentJobError

if TYPE_CHECKING:
    from app.worker.handlers import JobContext

logger = logging.getLogger("app.worker")


@dataclass(frozen=True)
class Recipient:
    id: uuid.UUID
    email: str
    status: str
    email_verified: bool


def lookup_recipient(session: Session, email_normalized: str) -> Recipient | None:
    row = session.execute(
        text("SELECT id, email, status, email_verified FROM public.email_recipient_lookup(:e)"),
        {"e": email_normalized},
    ).first()
    return None if row is None else Recipient(row[0], row[1], row[2], bool(row[3]))


ELIGIBLE: dict[str, Callable[[Recipient], bool]] = {
    "verify_email": lambda r: r.status == "active" and not r.email_verified,
    "reset_password": lambda r: r.status == "active",
    "account_exists_notice": lambda r: True,
    "deletion_status": lambda r: r.status == "deletion_requested",
}

_PATHS = {
    "verify_email": "/verify-email",
    "reset_password": "/reset-password",
    "deletion_status": "/deletion-status",
}
_SUBJECTS = {
    "verify_email": "Confirm your email address",
    "reset_password": "Reset your password",
    "account_exists_notice": "Someone tried to register with your email address",
    "deletion_status": "Your account deletion request",
}


def build_message(template: str, to: str, token: str | None, base_url: str) -> EmailMessage:
    link = None
    if template in _PATHS:
        if not token:
            raise PermanentJobError("missing token")
        link = f"{base_url.rstrip('/')}{_PATHS[template]}#token={token}"
    if template == "account_exists_notice":
        body = (
            "Someone asked to create an Opportunity OS account with this email address, which "
            "already has one. If it was you, sign in or reset your password. Otherwise ignore "
            "this message."
        )
    elif template == "deletion_status" and link is not None:
        body = (
            "We received your request to delete your Opportunity OS account. Your data will be "
            "deleted after a short grace period. You can check the status of the request here "
            f"(the link works for 60 days):\n\n{link}\n"
        )
    elif link is not None:
        body = f"Open this link to continue (it expires soon and works once):\n\n{link}\n"
    else:
        body = "Your request was received."
    return EmailMessage(to=to, subject=_SUBJECTS[template], body=body, link=link)


class SendEmailHandler:
    def __init__(self, private_key: str, sender: EmailSender, base_url: str) -> None:
        self._private_key = private_key
        self._sender = sender
        self._base_url = base_url

    def __call__(self, ctx: JobContext) -> None:
        job = ctx.job
        template = str(job.payload.get("template", ""))
        raw_user = job.payload.get("user_id")
        try:
            payload_user = None if raw_user is None else uuid.UUID(str(raw_user))
            sealed = open_sealed(
                self._private_key,
                job.sealed_secret,
                job_id=job.id,
                template=template,
                user_id=payload_user,
                created_at=job.created_at,
            )
        except (SealError, ValueError):
            raise PermanentJobError("sealed secret refused") from None
        rule = ELIGIBLE.get(template)
        if rule is None:
            raise PermanentJobError("unknown template")
        recipient = lookup_recipient(ctx.session, sealed.recipient_email_normalized)
        if recipient is None or not rule(recipient):
            log_event(logger, logging.INFO, "worker.email_dropped", job_type="send_email")
            return  # succeeded, nothing sent, secret NULLed by the terminal transition
        if payload_user is not None and recipient.id != payload_user:
            log_event(logger, logging.INFO, "worker.email_dropped", job_type="send_email")
            return
        self._sender.send(build_message(template, recipient.email, sealed.token, self._base_url))
        log_event(logger, logging.INFO, "worker.email_sent", job_type="send_email")
