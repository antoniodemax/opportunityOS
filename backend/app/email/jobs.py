"""Enqueue a sealed ``send_email`` job (P1-T09 acceptance 5; DATABASE_SCHEMA 6.1, N-1).

Called in the SAME transaction as the token insert. ``payload`` carries only non-secret ids
(template, user id or null); the raw token and the recipient address exist only inside
``sealed_secret``, sealed to the worker's public key.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.email.seal import SealedEmail, seal
from app.queue.service import enqueue

SEND_EMAIL = "send_email"


def enqueue_email(
    session: Session,
    public_key: str,
    *,
    template: str,
    user_id: uuid.UUID | None,
    email_normalized: str,
    token: str | None,
    extra: Mapping[str, str] | None = None,
) -> uuid.UUID:
    """``extra``: further non-secret ids for the payload (``deletion_request_id``, P1-T21)."""
    job_id = uuid.uuid4()
    sealed = seal(
        public_key,
        SealedEmail(
            job_id=job_id,
            template=template,
            user_id=user_id,
            recipient_email_normalized=email_normalized,
            token=token,
            issued_at=datetime.now(UTC),
        ),
    )
    payload: dict[str, str | None] = {
        **(extra or {}),
        "template": template,
        "user_id": None if user_id is None else str(user_id),
    }
    return enqueue(session, SEND_EMAIL, payload, job_id=job_id, sealed_secret=sealed)
