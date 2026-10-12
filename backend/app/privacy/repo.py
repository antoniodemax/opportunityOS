"""Privacy SQL (P1-T21). Writes go only through definers (DATABASE_SCHEMA 3.6, 6.3).

Reads of the caller's own rows take ``scope: TenantScope`` (repository scope lint); RLS on
``app.user_id`` is the backstop. ``deletion_requests`` is never read directly (no app-role
privilege): only through ``deletion_status_lookup``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.orm import Session

from app.platform.ctxproof import SQL_ARG, CtxProof
from app.platform.tenancy import TenantScope


def account(session: Session, scope: TenantScope) -> dict[str, Any] | None:
    row = session.execute(
        text(
            "SELECT email, created_at, email_verified_at, status FROM public.users WHERE id = :uid"
        ),
        {"uid": scope.user_id},
    ).first()
    if row is None:
        return None
    return {
        "email": row[0],
        "created_at": row[1].isoformat(),
        "email_verified_at": None if row[2] is None else row[2].isoformat(),
        "status": row[3],
    }


def acceptances(session: Session, scope: TenantScope) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT d.kind, d.version, d.content_sha256, a.accepted_at "
            "FROM public.policy_acceptances a "
            "JOIN public.policy_documents d ON d.id = a.policy_document_id "
            "WHERE a.user_id = :uid ORDER BY a.accepted_at, d.kind"
        ),
        {"uid": scope.user_id},
    ).all()
    return [
        {
            "kind": r[0],
            "version": r[1],
            "content_hash": bytes(r[2]).hex(),
            "accepted_at": r[3].isoformat(),
        }
        for r in rows
    ]


def grace_minutes(session: Session) -> int:
    return int(
        session.execute(
            text("SELECT deletion_grace_minutes FROM public.system_settings WHERE id")
        ).scalar_one()
    )


@dataclass(frozen=True)
class StatusChange:
    outcome: str
    request_id: uuid.UUID | None
    requested_at: datetime | None


_SET_STATUS = text(
    "SELECT o_outcome, o_request_id, o_requested_at "  # noqa: S608 fixed SQL_ARG constant
    f"FROM public.user_set_status(:s, :h, {SQL_ARG})"
).bindparams(bindparam("ctx_mac", type_=BYTEA), bindparam("h", type_=BYTEA))


def user_set_status(
    session: Session, status: str, token_hash: bytes, proof: CtxProof
) -> StatusChange:
    row = session.execute(_SET_STATUS, {"s": status, "h": token_hash, **proof.params()}).one()
    return StatusChange(str(row[0]), row[1], row[2])


_LOOKUP = text("SELECT public.deletion_status_lookup(:h)").bindparams(bindparam("h", type_=BYTEA))


def deletion_status_lookup(session: Session, token_hash: bytes) -> str | None:
    value = session.execute(_LOOKUP, {"h": token_hash}).scalar_one_or_none()
    return None if value is None else str(value)
