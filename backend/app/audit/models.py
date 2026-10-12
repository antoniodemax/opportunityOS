"""ORM mirror of the audit tables (migration 0002_audit_queue; DATABASE_SCHEMA 6.2).

Declared so ``alembic check`` (M-drift) sees the tables. They are READ-ONLY for the
application: app roles hold no INSERT/UPDATE/DELETE, and every write goes through the definer
``audit_append`` (``app.audit.service.record``). CHECKs, triggers, RLS and grants are asserted
from ``pg_catalog`` (tests/migrations).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, LargeBinary, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import DateTime, Uuid

from app.platform.db import Base


class AuditPrincipal(Base):
    """``user_id`` references ``users`` (FK added in 0003_identity, P1-T09)."""

    __tablename__ = "audit_principals"
    __table_args__ = (UniqueConstraint("user_id", name="uq_audit_principals_user_id"),)

    principal_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))


class AuditChainHead(Base):
    __tablename__ = "audit_chain_heads"

    scope: Mapped[str] = mapped_column(Text, primary_key=True)
    last_seq: Mapped[int] = mapped_column(BigInteger)
    last_hash: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class AuditEventRow(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        UniqueConstraint("scope", "seq", name="uq_audit_events_scope_seq"),
        Index(
            "uq_audit_one_consumed_per_approval",
            "subject_id",
            unique=True,
            postgresql_where=text("action = 'approval.consumed'::text"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    scope: Mapped[str] = mapped_column(Text)
    seq: Mapped[int] = mapped_column(BigInteger)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_type: Mapped[str] = mapped_column(Text)
    actor_ref: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(Text)
    subject_type: Mapped[str | None] = mapped_column(Text)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    outcome: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary)
    event_hash: Mapped[bytes] = mapped_column(LargeBinary)


class AuthFailureEvent(Base):
    """Non-chained, short-retention log of noisy unauthenticated events (6.2, D10)."""

    __tablename__ = "auth_failure_events"
    __table_args__ = (Index("ix_auth_failure_events_occurred_at", "occurred_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    event: Mapped[str] = mapped_column(Text)
    key_hash: Mapped[bytes] = mapped_column(LargeBinary)
    request_id: Mapped[str | None] = mapped_column(Text)
