"""``audit.record()``: the only application writer of the audit chain (P1-T07 acceptance 4).

It calls the definer ``public.audit_append`` (DATABASE_SCHEMA 6.2): the database derives the
scope from ``app.user_id`` (raising when unset), applies the per-role action allowlist and the
``details`` allowlist, and chains the row. App roles have no INSERT on the audit tables, so there
is no other path. ``details`` is validated here first so a bad call fails before any SQL.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.audit.chain import validate_details

Outcome = Literal["success", "denied", "error"]

_APPEND = text(
    "SELECT public.audit_append(:action, :outcome, :subject_type, :subject_id, :reason_code, "
    "CAST(:details AS jsonb))"
)


def record(
    session: Session,
    action: str,
    *,
    outcome: Outcome = "success",
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    reason_code: str | None = None,
    details: Mapping[str, Any] | None = None,
) -> uuid.UUID:
    """Append one event in the caller's transaction; returns the event id."""
    clean = validate_details(details or {})
    event_id = session.execute(
        _APPEND,
        {
            "action": action,
            "outcome": outcome,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "reason_code": reason_code,
            "details": json.dumps(clean, separators=(",", ":"), sort_keys=True),
        },
    ).scalar_one()
    return uuid.UUID(str(event_id))
