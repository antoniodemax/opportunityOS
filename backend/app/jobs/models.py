"""ORM mirror of the sources/jobs tables (migration 0005_sources_jobs; DATABASE_SCHEMA 5.1-5.7).

Declared so ``alembic check`` sees the tables and so repositories can build Core statements.
CHECKs, RLS, grants, the ``jobs_url_host_check`` trigger and the TRUNCATE guards live in the
migration and are asserted from ``pg_catalog`` (privilege matrix, RLS registry, tests).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    Boolean,
    Computed,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, DOMAIN, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Date, DateTime, Uuid

from app.platform.db import Base

_NOW = text("now()")
_TS = DateTime(timezone=True)
SAFE_HTTPS_URL = DOMAIN("safe_https_url", Text(), create_type=False)

SEARCH_TSV_SQL = (
    "setweight(to_tsvector('simple'::regconfig, COALESCE(title, ''::text)), 'A'::\"char\") || "
    "setweight(to_tsvector('simple'::regconfig, COALESCE(company, ''::text)), 'B'::\"char\") || "
    "setweight(to_tsvector('simple'::regconfig, COALESCE(description_text, ''::text)), "
    "'C'::\"char\")"
)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    key: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    access_method: Mapped[str] = mapped_column(Text)
    terms_url: Mapped[str] = mapped_column(Text)
    terms_reviewed_on: Mapped[date | None] = mapped_column(Date)
    legal_basis: Mapped[str] = mapped_column(Text)
    rate_limit_per_hour: Mapped[int] = mapped_column(Integer)
    min_interval_seconds: Mapped[int] = mapped_column(Integer)
    attribution_text: Mapped[str] = mapped_column(Text)
    storage_rule: Mapped[str] = mapped_column(Text)
    retention_days: Mapped[int | None] = mapped_column(Integer)
    geography: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    failure_behavior: Mapped[str] = mapped_column(Text)
    allowed_hosts: Mapped[list[str]] = mapped_column(ARRAY(Text))
    listing_hosts: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    owner_decision: Mapped[str] = mapped_column(Text, server_default=text("'pending'::text"))
    owner_decision_on: Mapped[date | None] = mapped_column(Date)
    owner_decision_note: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    next_run_at: Mapped[datetime | None] = mapped_column(_TS)
    last_success_at: Mapped[datetime | None] = mapped_column(_TS)
    last_error_at: Mapped[datetime | None] = mapped_column(_TS)
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_pass_at: Mapped[datetime | None] = mapped_column(_TS)
    last_status_at: Mapped[datetime | None] = mapped_column(_TS)
    consecutive_deferrals: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    adapter_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)


class SourceRun(Base):
    __tablename__ = "source_runs"
    __table_args__ = (
        Index("ix_source_runs_source_id_started_at", "source_id", text("started_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sources.id"))
    started_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)
    finished_at: Mapped[datetime | None] = mapped_column(_TS)
    status: Mapped[str] = mapped_column(Text, server_default=text("'running'::text"))
    outcome: Mapped[str | None] = mapped_column(Text)
    items_fetched: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    items_upserted: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    items_unchanged: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    items_quarantined: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_summary: Mapped[str | None] = mapped_column(Text)
    failures: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("source_id", "source_job_id", name="uq_jobs_source_job"),
        Index("ix_jobs_search_tsv", "search_tsv", postgresql_using="gin"),
        Index("ix_jobs_company_lower", text("lower(company)")),
        Index("ix_jobs_arrangement", "work_arrangement"),
        Index("ix_jobs_dedup", "dedup_key"),
        Index("ix_jobs_visible", "source_id", text("last_seen_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sources.id"))
    source_job_id: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    company: Mapped[str] = mapped_column(Text)
    locations: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    work_arrangement: Mapped[str] = mapped_column(Text, server_default=text("'unknown'::text"))
    arrangement_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    country_restrictions: Mapped[list[str] | None] = mapped_column(ARRAY(CHAR(2)))
    employment_type: Mapped[str | None] = mapped_column(Text)
    seniority: Mapped[str | None] = mapped_column(Text)
    salary_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    salary_max: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    salary_currency: Mapped[str | None] = mapped_column(CHAR(3))
    salary_period: Mapped[str | None] = mapped_column(Text)
    description_sanitized: Mapped[list[Any] | None] = mapped_column(JSONB)
    description_text: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(SAFE_HTTPS_URL)
    apply_url: Mapped[str | None] = mapped_column(SAFE_HTTPS_URL)
    sponsorship_status: Mapped[str] = mapped_column(Text, server_default=text("'unstated'::text"))
    sponsorship_evidence_quote: Mapped[str | None] = mapped_column(Text)
    sponsorship_evidence_url: Mapped[str | None] = mapped_column(SAFE_HTTPS_URL)
    posted_at: Mapped[datetime | None] = mapped_column(_TS)
    fetched_at: Mapped[datetime] = mapped_column(_TS)
    last_seen_at: Mapped[datetime] = mapped_column(_TS)
    missed_refreshes: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    expires_at: Mapped[datetime | None] = mapped_column(_TS)
    closed_at: Mapped[datetime | None] = mapped_column(_TS)
    status_checked_at: Mapped[datetime | None] = mapped_column(_TS)
    raw_hash: Mapped[bytes] = mapped_column(LargeBinary)
    raw_description_sha256: Mapped[bytes | None] = mapped_column(LargeBinary)
    dedup_key: Mapped[str] = mapped_column(Text)
    canonical_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    search_tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed(SEARCH_TSV_SQL, persisted=True))
    taken_down_at: Mapped[datetime | None] = mapped_column(_TS)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)


# Keyset index for the default sort (``coalesce(posted_at, fetched_at) DESC, id DESC``).
Index(
    "ix_jobs_posted",
    func.coalesce(Job.posted_at, Job.fetched_at).desc(),
    Job.id.desc(),
)


class JobTombstone(Base):
    __tablename__ = "job_tombstones"
    __table_args__ = (UniqueConstraint("source_id", "source_job_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sources.id"))
    source_job_id: Mapped[str] = mapped_column(Text)
    canonical_url_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class JobUserState(Base):
    __tablename__ = "job_user_states"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "job_id"),
        Index(
            "ix_job_user_states_saved",
            "user_id",
            text("saved_at DESC"),
            postgresql_where=text("saved_at IS NOT NULL"),
        ),
        Index(
            "ix_job_user_states_dismissed",
            "user_id",
            postgresql_where=text("dismissed_at IS NOT NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("jobs.id", ondelete="CASCADE"))
    saved_at: Mapped[datetime | None] = mapped_column(_TS)
    dismissed_at: Mapped[datetime | None] = mapped_column(_TS)
    updated_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)


class JobReport(Base):
    __tablename__ = "job_reports"
    __table_args__ = (
        Index("ix_job_reports_status_created_at", "status", "created_at"),
        Index("ix_job_reports_user_id", "user_id"),
        Index(
            "uq_job_reports_open",
            "user_id",
            "job_id",
            unique=True,
            postgresql_where=text("status = 'open'::text"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("jobs.id"))
    reason: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'::text"))
    resolved_by_principal: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)
    resolved_at: Mapped[datetime | None] = mapped_column(_TS)


class MatchResultRow(Base):
    __tablename__ = "match_results"
    __table_args__ = (PrimaryKeyConstraint("user_id", "job_id", "algo_version"),)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("jobs.id", ondelete="CASCADE"))
    algo_version: Mapped[str] = mapped_column(Text)
    profile_revision: Mapped[int] = mapped_column(Integer)
    job_raw_hash: Mapped[bytes] = mapped_column(LargeBinary)
    fit_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    components: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    eligibility: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    computed_at: Mapped[datetime] = mapped_column(_TS, server_default=_NOW)
