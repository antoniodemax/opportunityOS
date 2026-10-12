"""Profile: preferences (1:1) and the six fact collections.

Revision ID: 0004_profile
Revises: 0003_identity
Create Date: 2026-10-12

P1-T12. DATABASE_SCHEMA 4 (tables, CHECKs), 2.1 (privilege matrix row "profiles, profile_*":
``app_api`` SELECT/INSERT/UPDATE/DELETE, ``app_worker`` SELECT, all RLS-scoped; ``purge_owner``
SELECT and DELETE on every U/C table), 2.3 (ENABLE + FORCE RLS with the fail-closed
``app.user_id`` policy; explicit ``purge_owner`` policy), 2.1 L-1 (BEFORE TRUNCATE guard).

All tables are class C with a denormalized ``user_id`` FK to ``users`` ON DELETE CASCADE. Every
text column has a max-length CHECK; URL columns are http/https only; ``source`` is one of the
three FR-PROF-3.1 values (the API forces ``user_entered``). Array element lengths are validated
by the API (a CHECK cannot iterate an array without a helper function); the CHECKs cap the
array cardinality. Tables are created empty in this revision, so plain CREATE INDEX is safe.

Downgrade drops the seven tables (data loss by design; rehearsed on staging only, rule 5).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from migrations.helpers import (
    block_truncate,
    enable_user_rls,
    grant_app_roles,
    grant_owner_role,
    owner_policy,
)

revision: str = "0004_profile"
down_revision: str | None = "0003_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FACT_TABLES = (
    "profile_skills",
    "profile_experiences",
    "profile_educations",
    "profile_projects",
    "profile_credentials",
    "profile_links",
)
TABLES = ("profiles", *FACT_TABLES)

_URL_RE = "'^https?://[^[:space:]]+$'"


def _common(table: str) -> str:
    """Columns and constraints shared by every fact table (DATABASE_SCHEMA 4 "Common columns")."""
    return f"""
          id uuid NOT NULL,
          user_id uuid NOT NULL,
          source text NOT NULL DEFAULT 'user_entered',
          source_span jsonb NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_{table} PRIMARY KEY (id),
          CONSTRAINT fk_{table}_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT ck_{table}_source CHECK (
            source IN ('user_entered', 'resume_extracted', 'confirmed_from_extraction')),
          CONSTRAINT ck_{table}_source_span CHECK (
            source_span IS NULL OR pg_catalog.jsonb_typeof(source_span) = 'object')"""


def _len(table: str, column: str, maximum: int, *, required: bool) -> str:
    low = "BETWEEN 1 AND" if required else "<="
    expr = f"char_length({column}) {low} {maximum}"
    if not required:
        expr = f"{column} IS NULL OR {expr}"
    return f"CONSTRAINT ck_{table}_{column}_length CHECK ({expr})"


def _url(table: str, *, required: bool) -> str:
    expr = f"char_length(url) <= 2048 AND url ~ {_URL_RE}"
    if not required:
        expr = f"url IS NULL OR ({expr})"
    return f"CONSTRAINT ck_{table}_url CHECK ({expr})"


def _create_tables() -> None:
    op.execute(
        """
        CREATE TABLE public.profiles (
          user_id uuid NOT NULL,
          display_name text NULL,
          headline text NULL,
          seniority text NULL,
          role_preferences text[] NOT NULL DEFAULT '{}',
          work_arrangements text[] NOT NULL DEFAULT '{}',
          salary_currency char(3) NULL,
          salary_min numeric(12, 2) NULL,
          salary_max numeric(12, 2) NULL,
          salary_period text NULL,
          target_countries char(2)[] NOT NULL DEFAULT '{}',
          relocation text NULL,
          sponsorship_needed text NULL,
          languages jsonb NOT NULL DEFAULT '[]',
          current_country char(2) NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_profiles PRIMARY KEY (user_id),
          CONSTRAINT fk_profiles_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT ck_profiles_display_name_length CHECK (
            display_name IS NULL OR char_length(display_name) <= 200),
          CONSTRAINT ck_profiles_headline_length CHECK (
            headline IS NULL OR char_length(headline) <= 300),
          CONSTRAINT ck_profiles_seniority CHECK (seniority IS NULL OR seniority IN (
            'intern', 'junior', 'mid', 'senior', 'lead', 'principal', 'executive')),
          CONSTRAINT ck_profiles_role_preferences CHECK (
            pg_catalog.cardinality(role_preferences) <= 50),
          CONSTRAINT ck_profiles_work_arrangements CHECK (
            work_arrangements <@ ARRAY['worldwide_remote', 'country_remote', 'hybrid',
                                       'onsite']::text[]),
          CONSTRAINT ck_profiles_salary_currency CHECK (
            salary_currency IS NULL OR salary_currency ~ '^[A-Z]{3}$'),
          CONSTRAINT ck_profiles_salary_period CHECK (
            salary_period IS NULL OR salary_period IN ('hour', 'day', 'month', 'year')),
          CONSTRAINT ck_profiles_salary_nonnegative CHECK (
            (salary_min IS NULL OR salary_min >= 0) AND (salary_max IS NULL OR salary_max >= 0)),
          CONSTRAINT ck_profiles_salary_range CHECK (
            salary_min IS NULL OR salary_max IS NULL OR salary_min <= salary_max),
          CONSTRAINT ck_profiles_salary_unit CHECK (
            (salary_currency IS NULL) = (salary_period IS NULL)
            AND (salary_currency IS NULL) = (salary_min IS NULL AND salary_max IS NULL)),
          CONSTRAINT ck_profiles_target_countries CHECK (
            pg_catalog.cardinality(target_countries) <= 250),
          CONSTRAINT ck_profiles_relocation CHECK (
            relocation IS NULL OR relocation IN ('yes', 'no', 'conditional')),
          CONSTRAINT ck_profiles_sponsorship_needed CHECK (
            sponsorship_needed IS NULL OR sponsorship_needed IN ('yes', 'no', 'unsure')),
          CONSTRAINT ck_profiles_languages CHECK (
            pg_catalog.jsonb_typeof(languages) = 'array'
            AND pg_catalog.jsonb_array_length(languages) <= 50),
          CONSTRAINT ck_profiles_current_country CHECK (
            current_country IS NULL OR current_country ~ '^[A-Z]{2}$')
        )
        """
    )
    t = "profile_skills"
    op.execute(
        f"""
        CREATE TABLE public.{t} ({_common(t)},
          name text NOT NULL,
          level text NULL,
          years numeric(4, 1) NULL,
          {_len(t, "name", 100, required=True)},
          {_len(t, "level", 50, required=False)},
          CONSTRAINT ck_{t}_years CHECK (years IS NULL OR (years >= 0 AND years <= 80))
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(f"CREATE INDEX ix_{t}_user_id ON public.{t} (user_id)")
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        f"CREATE UNIQUE INDEX uq_{t}_user_id_lower_name ON public.{t} (user_id, lower(name))"
    )

    t = "profile_experiences"
    op.execute(
        f"""
        CREATE TABLE public.{t} ({_common(t)},
          title text NOT NULL,
          company text NOT NULL,
          start_date date NOT NULL,
          end_date date NULL,
          description text NULL,
          {_len(t, "title", 200, required=True)},
          {_len(t, "company", 200, required=True)},
          {_len(t, "description", 4000, required=False)},
          CONSTRAINT ck_{t}_dates CHECK (end_date IS NULL OR end_date >= start_date)
        )
        """
    )
    t = "profile_educations"
    op.execute(
        f"""
        CREATE TABLE public.{t} ({_common(t)},
          institution text NOT NULL,
          credential text NULL,
          field text NULL,
          start_date date NULL,
          end_date date NULL,
          {_len(t, "institution", 200, required=True)},
          {_len(t, "credential", 200, required=False)},
          {_len(t, "field", 200, required=False)},
          CONSTRAINT ck_{t}_dates CHECK (
            end_date IS NULL OR start_date IS NULL OR end_date >= start_date)
        )
        """
    )
    t = "profile_projects"
    op.execute(
        f"""
        CREATE TABLE public.{t} ({_common(t)},
          name text NOT NULL,
          description text NULL,
          url text NULL,
          skills text[] NOT NULL DEFAULT '{{}}',
          {_len(t, "name", 200, required=True)},
          {_len(t, "description", 4000, required=False)},
          {_url(t, required=False)},
          CONSTRAINT ck_{t}_skills CHECK (pg_catalog.cardinality(skills) <= 50)
        )
        """
    )
    t = "profile_credentials"
    op.execute(
        f"""
        CREATE TABLE public.{t} ({_common(t)},
          name text NOT NULL,
          issuer text NULL,
          issued_on date NULL,
          expires_on date NULL,
          url text NULL,
          {_len(t, "name", 200, required=True)},
          {_len(t, "issuer", 200, required=False)},
          {_url(t, required=False)},
          CONSTRAINT ck_{t}_dates CHECK (
            expires_on IS NULL OR issued_on IS NULL OR expires_on >= issued_on)
        )
        """
    )
    t = "profile_links"
    op.execute(
        f"""
        CREATE TABLE public.{t} ({_common(t)},
          label text NOT NULL,
          url text NOT NULL,
          {_len(t, "label", 100, required=True)},
          {_url(t, required=True)},
          CONSTRAINT uq_{t}_user_id_url UNIQUE (user_id, url)
        )
        """
    )
    for table in ("profile_experiences", "profile_educations", "profile_projects"):
        # migration-lint: allow index-not-concurrent -- table created empty in this revision
        op.execute(f"CREATE INDEX ix_{table}_user_id ON public.{table} (user_id)")
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE INDEX ix_profile_credentials_user_id ON public.profile_credentials (user_id)"
    )


def _security() -> None:
    for table in TABLES:
        grant_app_roles(table, api=["SELECT", "INSERT", "UPDATE", "DELETE"], worker=["SELECT"])
        grant_owner_role(table, "purge_owner", ["SELECT", "DELETE"])
        enable_user_rls(table)
        owner_policy(table, "purge_owner")
        block_truncate(table)


def upgrade() -> None:
    _create_tables()
    _security()


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE public.{table}")
