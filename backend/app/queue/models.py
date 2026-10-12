"""ORM mirror of ``background_jobs`` (migration 0002_audit_queue; DATABASE_SCHEMA 6.1).

Declared so ``alembic check`` (M-drift) sees the table. Columns, server defaults, the primary key
and the named indexes are compared by Alembic; CHECK constraints, triggers and grants are not,
and are asserted from ``pg_catalog`` instead (tests/migrations). The queue code uses explicit
SQL (``app.queue.service``) so every statement is visibly written to pass the worker guard.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Index, Integer, LargeBinary, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import DateTime, Uuid

from app.platform.db import Base

_LIVE = text("status IN ('queued', 'running')")


class BackgroundJob(Base):
    __tablename__ = "background_jobs"
    __table_args__ = (
        Index("uq_jobs_dedupe", "dedupe_key", unique=True, postgresql_where=_LIVE),
        Index("ix_bg_jobs_due", "run_at", postgresql_where=_LIVE),
        Index(
            "ix_bg_jobs_finished",
            "finished_at",
            postgresql_where=text("status IN ('succeeded', 'dead', 'cancelled')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    sealed_secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    dedupe_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'::text"))
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, server_default=text("5"))
    locked_by: Mapped[str | None] = mapped_column(Text)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
