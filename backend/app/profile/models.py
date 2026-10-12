"""ORM mirror of the profile tables (migration 0004_profile; DATABASE_SCHEMA 4).

Declared so ``alembic check`` sees the tables and so ``app.profile.repo`` can build Core
statements from them. CHECKs, RLS, grants and the TRUNCATE guard live in the migration and are
asserted from ``pg_catalog`` (tests/migrations privilege matrix, tests/security).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CHAR, ForeignKey, Index, Numeric, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Date, DateTime, Uuid

from app.platform.db import Base

_NOW = text("now()")
_FK_USER = "users.id"


class Profile(Base):
    __tablename__ = "profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey(_FK_USER, ondelete="CASCADE"), primary_key=True
    )
    display_name: Mapped[str | None] = mapped_column(Text)
    headline: Mapped[str | None] = mapped_column(Text)
    seniority: Mapped[str | None] = mapped_column(Text)
    role_preferences: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    work_arrangements: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    salary_currency: Mapped[str | None] = mapped_column(CHAR(3))
    salary_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    salary_max: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    salary_period: Mapped[str | None] = mapped_column(Text)
    target_countries: Mapped[list[str]] = mapped_column(
        ARRAY(CHAR(2)), server_default=text("'{}'::bpchar[]")
    )
    relocation: Mapped[str | None] = mapped_column(Text)
    sponsorship_needed: Mapped[str | None] = mapped_column(Text)
    languages: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    current_country: Mapped[str | None] = mapped_column(CHAR(2))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class _FactColumns:
    """Common fact columns (DATABASE_SCHEMA 4)."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey(_FK_USER, ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(Text, server_default=text("'user_entered'::text"))
    source_span: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class ProfileSkill(_FactColumns, Base):
    __tablename__ = "profile_skills"
    __table_args__ = (
        Index("ix_profile_skills_user_id", "user_id"),
        Index("uq_profile_skills_user_id_lower_name", "user_id", text("lower(name)"), unique=True),
    )

    name: Mapped[str] = mapped_column(Text)
    level: Mapped[str | None] = mapped_column(Text)
    years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))


class ProfileExperience(_FactColumns, Base):
    __tablename__ = "profile_experiences"
    __table_args__ = (Index("ix_profile_experiences_user_id", "user_id"),)

    title: Mapped[str] = mapped_column(Text)
    company: Mapped[str] = mapped_column(Text)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str | None] = mapped_column(Text)


class ProfileEducation(_FactColumns, Base):
    __tablename__ = "profile_educations"
    __table_args__ = (Index("ix_profile_educations_user_id", "user_id"),)

    institution: Mapped[str] = mapped_column(Text)
    credential: Mapped[str | None] = mapped_column(Text)
    field: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)


class ProfileProject(_FactColumns, Base):
    __tablename__ = "profile_projects"
    __table_args__ = (Index("ix_profile_projects_user_id", "user_id"),)

    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    skills: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))


class ProfileCredential(_FactColumns, Base):
    __tablename__ = "profile_credentials"
    __table_args__ = (Index("ix_profile_credentials_user_id", "user_id"),)

    name: Mapped[str] = mapped_column(Text)
    issuer: Mapped[str | None] = mapped_column(Text)
    issued_on: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    url: Mapped[str | None] = mapped_column(Text)


class ProfileLink(_FactColumns, Base):
    __tablename__ = "profile_links"
    __table_args__ = (UniqueConstraint("user_id", "url", name="uq_profile_links_user_id_url"),)

    label: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)


FACT_MODELS: dict[str, type[_FactColumns]] = {
    "skills": ProfileSkill,
    "experiences": ProfileExperience,
    "educations": ProfileEducation,
    "projects": ProfileProject,
    "credentials": ProfileCredential,
    "links": ProfileLink,
}
