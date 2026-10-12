"""``deletion_requests`` (P1-T21; DATABASE_SCHEMA 6.3). Mirrors migration 0007 for drift checks.

Class S: keyed by the audit principal, not ``user_id``, so the row survives the purge. No app
role holds any privilege on it; it is read and written only by the definers
``user_set_status``, ``deletion_status_lookup``, ``delete_user`` and ``deletion_sla_status``.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, LargeBinary, Text, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.db import Base


class DeletionRequest(Base):
    __tablename__ = "deletion_requests"
    __table_args__ = (
        UniqueConstraint("status_token_hash", name="uq_deletion_requests_status_token_hash"),
        Index(
            "uq_deletion_requests_open",
            "user_audit_principal",
            unique=True,
            postgresql_where=text("status = ANY (ARRAY['queued'::text, 'purging'::text])"),
        ),
        Index("ix_deletion_requests_status", "status", "completed_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_audit_principal: Mapped[uuid.UUID] = mapped_column(Uuid)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'::text"))
    status_token_hash: Mapped[bytes] = mapped_column(LargeBinary)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
