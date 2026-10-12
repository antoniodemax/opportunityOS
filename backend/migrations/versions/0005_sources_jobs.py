"""Sources and jobs: register, runs, jobs, tombstones, user states, reports, match cache.

Revision ID: 0005_sources_jobs
Revises: 0004_profile
Create Date: 2026-10-12

P1-T17 / P1-T19 / P1-T20 wiring. DATABASE_SCHEMA 5.1-5.7 (tables), 2.1 (privilege matrix rows
``sources``, ``source_runs``, ``jobs``, ``job_tombstones``, ``job_user_states``,
``match_results``, ``job_reports``; owner roles ``purge_owner`` and ``admin_owner``), 2.3 (RLS
on the class C tables), 5.3 M-13 (domain ``public.safe_https_url``) and N-4 (trigger
``jobs_url_host_check``), 6.1 (``retention_purge`` now also deletes ``source_runs`` older than
90 days).

Deviations from DATABASE_SCHEMA 5.x (recorded in docs/PROGRESS.md "T17/T19/T20-wiring"):
- ``safe_https_url`` path part excludes ``<``, ``>``, ``"``, ``'`` and the backtick besides
  whitespace (RG3 note; mirrors ``app.sources.adapter.safe_https_url``).
- ``sources`` gains ``last_pass_at``, ``last_status_at`` (adapter rate-limit state, the start of
  the last ATTEMPTED pass / status call), ``consecutive_deferrals`` (429 backoff), and
  ``owner_decision_on``/``owner_decision_note``; ``terms_reviewed_on`` is NULLable (the Jobicy
  row is seeded with it NULL until D-001; the enable CHECK requires it).
- ``jobs`` gains ``closed_at`` (explicit ``closed`` from the source status endpoint) and
  ``status_checked_at``.
- ``source_runs`` gains ``items_unchanged`` and ``outcome`` (the adapter's pass outcome code).
- ``job_reports.reason`` uses the SPA's set ``expired|inaccurate|spam|offensive|other``.

The Jobicy register row is seeded ``enabled=false``, ``owner_decision='pending'`` (D-001; live
ingestion is not authorized). Tables are created empty here, so plain CREATE INDEX is safe.
Downgrade restores the 0002 ``retention_purge`` body and drops everything created here.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from migrations.helpers import (
    as_owner,
    block_truncate,
    create_trigger,
    enable_user_rls,
    grant_app_roles,
    grant_owner_role,
    harden_invoker_function,
    owner_policy,
)

revision: str = "0005_sources_jobs"
down_revision: str | None = "0004_profile"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GLOBAL_TABLES = ("sources", "source_runs", "jobs", "job_tombstones")
USER_TABLES = ("job_user_states", "job_reports", "match_results")
TABLES = (*GLOBAL_TABLES, *USER_TABLES)

WORKER_SOURCE_COLUMNS = (
    "next_run_at",
    "last_success_at",
    "last_error_at",
    "consecutive_failures",
    "last_pass_at",
    "last_status_at",
    "consecutive_deferrals",
)

# M-13 + RG3: https, lower-case LDH host (>= 2 labels, alphabetic TLD), optional :443, path
# without whitespace, angle brackets, quotes or backtick.
SAFE_HTTPS_URL_RE = (
    r"^https://[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.[a-z]([a-z0-9-]{0,61}[a-z0-9])?([:]443)?"  # [:]: not a text() bind
    "(/[^[:space:]<>\"''`]*)?$"  # '' is one quote inside the SQL literal
)

_HOST_CHECK_FN = """
CREATE FUNCTION public.jobs_url_host_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_hosts text[];
  v_host text;
BEGIN
  SELECT s.listing_hosts INTO v_hosts FROM public.sources s WHERE s.id = NEW.source_id;
  IF v_hosts IS NULL THEN
    RAISE EXCEPTION 'jobs_url_host_check: unknown source' USING ERRCODE = 'check_violation';
  END IF;
  v_host := pg_catalog.substring(NEW.canonical_url, '^https://([^/:?#]+)');
  IF v_host IS NULL OR NOT (v_host = ANY (v_hosts)) THEN
    RAISE EXCEPTION 'jobs_url_host_check: canonical_url host not in listing_hosts'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.apply_url IS NOT NULL THEN
    v_host := pg_catalog.substring(NEW.apply_url, '^https://([^/:?#]+)');
    IF v_host IS NULL OR NOT (v_host = ANY (v_hosts)) THEN
      RAISE EXCEPTION 'jobs_url_host_check: apply_url host not in listing_hosts'
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END
$$
"""

_RETENTION_BODY = """
CREATE OR REPLACE FUNCTION public.retention_purge()
RETURNS TABLE (o_background_jobs integer, o_auth_failure_events integer, o_source_runs integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  -- Fixed constants, no parameters: nothing younger than the retention is ever deleted.
  DELETE FROM public.background_jobs
   WHERE status IN ('succeeded', 'dead', 'cancelled')
     AND finished_at < pg_catalog.clock_timestamp() - interval '30 days';
  GET DIAGNOSTICS o_background_jobs = ROW_COUNT;
  DELETE FROM public.auth_failure_events
   WHERE occurred_at < pg_catalog.clock_timestamp() - interval '7 days';
  GET DIAGNOSTICS o_auth_failure_events = ROW_COUNT;
  %SOURCE_RUNS%
  RETURN NEXT;
END
$$
"""
_RETENTION_NEW = _RETENTION_BODY.replace(
    "%SOURCE_RUNS%",
    "DELETE FROM public.source_runs\n"
    "   WHERE started_at < pg_catalog.clock_timestamp() - interval '90 days';\n"
    "  GET DIAGNOSTICS o_source_runs = ROW_COUNT;",
)
_RETENTION_OLD = _RETENTION_BODY.replace(
    "%SOURCE_RUNS%",
    "-- source_runs (90 days) is added by P1-T15 when the table exists.\n  o_source_runs := 0;",
)

_JOBICY_SEED = """
INSERT INTO public.sources (
  id, key, name, access_method, terms_url, terms_reviewed_on, legal_basis,
  rate_limit_per_hour, min_interval_seconds, attribution_text, storage_rule, retention_days,
  geography, failure_behavior, allowed_hosts, listing_hosts, owner_decision,
  owner_decision_note, enabled, adapter_key
) VALUES (
  '0b6f3f0e-6a8e-4c39-9b8e-2f1f6e0a5c01', 'jobicy', 'Jobicy',
  'Public JSON API GET https://jobicy.com/api/v2/remote-jobs (cursor pages) and '
  'GET https://jobicy.com/api/v2/remote-jobs/status (batch status); GET only, no key',
  'https://jobicy.com/jobs-rss-feed', NULL, 'permitted', 1, 3600,
  'Jobs provided by Jobicy', 'full', NULL, ARRAY['worldwide']::text[],
  'keep existing jobs; mark source stale; retry next hourly window',
  ARRAY['jobicy.com']::text[], ARRAY['jobicy.com']::text[], 'pending',
  'D-001 open: binding terms-of-use not read; live ingestion not authorized', false, 'jobicy'
)
"""


def _create_tables() -> None:
    op.execute(
        "CREATE DOMAIN public.safe_https_url AS text CHECK ("
        f"length(VALUE) <= 2048 AND VALUE ~ '{SAFE_HTTPS_URL_RE}')"
    )
    op.execute(
        """
        CREATE TABLE public.sources (
          id uuid NOT NULL,
          key text NOT NULL,
          name text NOT NULL,
          access_method text NOT NULL,
          terms_url text NOT NULL,
          terms_reviewed_on date NULL,
          legal_basis text NOT NULL,
          rate_limit_per_hour integer NOT NULL,
          min_interval_seconds integer NOT NULL,
          attribution_text text NOT NULL,
          storage_rule text NOT NULL,
          retention_days integer NULL,
          geography text[] NULL,
          failure_behavior text NOT NULL,
          allowed_hosts text[] NOT NULL,
          listing_hosts text[] NOT NULL DEFAULT '{}',
          owner_decision text NOT NULL DEFAULT 'pending',
          owner_decision_on date NULL,
          owner_decision_note text NULL,
          enabled boolean NOT NULL DEFAULT false,
          next_run_at timestamptz NULL,
          last_success_at timestamptz NULL,
          last_error_at timestamptz NULL,
          consecutive_failures integer NOT NULL DEFAULT 0,
          last_pass_at timestamptz NULL,
          last_status_at timestamptz NULL,
          consecutive_deferrals integer NOT NULL DEFAULT 0,
          adapter_key text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_sources PRIMARY KEY (id),
          CONSTRAINT uq_sources_key UNIQUE (key),
          CONSTRAINT ck_sources_key CHECK (key ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'),
          CONSTRAINT ck_sources_legal_basis CHECK (
            legal_basis IN ('licensed', 'permitted', 'not_permitted')),
          CONSTRAINT ck_sources_rate_limit CHECK (rate_limit_per_hour > 0),
          CONSTRAINT ck_sources_min_interval CHECK (min_interval_seconds >= 0),
          CONSTRAINT ck_sources_storage_rule CHECK (storage_rule IN ('full', 'metadata_only')),
          CONSTRAINT ck_sources_owner_decision CHECK (
            owner_decision IN ('approved', 'pending', 'rejected')),
          CONSTRAINT ck_sources_counters CHECK (
            consecutive_failures >= 0 AND consecutive_deferrals >= 0),
          CONSTRAINT ck_sources_enable_complete CHECK (
            NOT enabled OR (
              legal_basis <> 'not_permitted' AND owner_decision = 'approved'
              AND terms_reviewed_on IS NOT NULL AND attribution_text <> ''
              AND pg_catalog.array_length(allowed_hosts, 1) > 0
              AND pg_catalog.array_length(listing_hosts, 1) > 0))
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.source_runs (
          id uuid NOT NULL,
          source_id uuid NOT NULL,
          started_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz NULL,
          status text NOT NULL DEFAULT 'running',
          outcome text NULL,
          items_fetched integer NOT NULL DEFAULT 0,
          items_upserted integer NOT NULL DEFAULT 0,
          items_unchanged integer NOT NULL DEFAULT 0,
          items_quarantined integer NOT NULL DEFAULT 0,
          error_summary text NULL,
          failures jsonb NOT NULL DEFAULT '[]',
          CONSTRAINT pk_source_runs PRIMARY KEY (id),
          CONSTRAINT fk_source_runs_source_id_sources FOREIGN KEY (source_id)
            REFERENCES public.sources (id),
          CONSTRAINT ck_source_runs_status CHECK (
            status IN ('running', 'success', 'partial', 'failed')),
          CONSTRAINT ck_source_runs_error_summary CHECK (
            error_summary IS NULL OR char_length(error_summary) <= 200),
          CONSTRAINT ck_source_runs_failures CHECK (
            pg_catalog.jsonb_typeof(failures) = 'array'
            AND pg_catalog.jsonb_array_length(failures) <= 1000)
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE INDEX ix_source_runs_source_id_started_at "
        "ON public.source_runs (source_id, started_at DESC)"
    )
    op.execute(
        """
        CREATE TABLE public.jobs (
          id uuid NOT NULL,
          source_id uuid NOT NULL,
          source_job_id text NOT NULL,
          title text NOT NULL,
          company text NOT NULL,
          locations jsonb NOT NULL DEFAULT '[]',
          work_arrangement text NOT NULL DEFAULT 'unknown',
          arrangement_evidence jsonb NULL,
          country_restrictions char(2)[] NULL,
          employment_type text NULL,
          seniority text NULL,
          salary_min numeric(12, 2) NULL,
          salary_max numeric(12, 2) NULL,
          salary_currency char(3) NULL,
          salary_period text NULL,
          description_sanitized jsonb NULL,
          description_text text NULL,
          canonical_url public.safe_https_url NOT NULL,
          apply_url public.safe_https_url NULL,
          sponsorship_status text NOT NULL DEFAULT 'unstated',
          sponsorship_evidence_quote text NULL,
          sponsorship_evidence_url text NULL,
          posted_at timestamptz NULL,
          fetched_at timestamptz NOT NULL,
          last_seen_at timestamptz NOT NULL,
          missed_refreshes integer NOT NULL DEFAULT 0,
          expires_at timestamptz NULL,
          closed_at timestamptz NULL,
          status_checked_at timestamptz NULL,
          raw_hash bytea NOT NULL,
          raw_description_sha256 bytea NULL,
          dedup_key text NOT NULL,
          canonical_group_id uuid NULL,
          search_tsv tsvector GENERATED ALWAYS AS (
            setweight(to_tsvector('simple'::regconfig, coalesce(title, '')), 'A')
            || setweight(to_tsvector('simple'::regconfig, coalesce(company, '')), 'B')
            || setweight(to_tsvector('simple'::regconfig, coalesce(description_text, '')), 'C')
          ) STORED,
          taken_down_at timestamptz NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_jobs PRIMARY KEY (id),
          CONSTRAINT fk_jobs_source_id_sources FOREIGN KEY (source_id)
            REFERENCES public.sources (id),
          CONSTRAINT uq_jobs_source_job UNIQUE (source_id, source_job_id),
          CONSTRAINT ck_jobs_source_job_id CHECK (char_length(source_job_id) BETWEEN 1 AND 200),
          CONSTRAINT ck_jobs_title CHECK (char_length(title) BETWEEN 1 AND 300),
          CONSTRAINT ck_jobs_company CHECK (char_length(company) BETWEEN 1 AND 200),
          CONSTRAINT ck_jobs_locations CHECK (pg_catalog.jsonb_typeof(locations) = 'array'),
          CONSTRAINT ck_jobs_work_arrangement CHECK (work_arrangement IN (
            'worldwide_remote', 'country_remote', 'remote_region_unstated', 'hybrid', 'onsite',
            'unknown')),
          CONSTRAINT ck_jobs_country_restrictions CHECK (
            country_restrictions IS NULL OR work_arrangement = 'country_remote'),
          CONSTRAINT ck_jobs_salary_currency CHECK (
            salary_currency IS NULL OR salary_currency ~ '^[A-Z]{3}$'),
          CONSTRAINT ck_jobs_salary_range CHECK (
            salary_min IS NULL OR salary_max IS NULL OR salary_min <= salary_max),
          CONSTRAINT ck_jobs_salary_period CHECK (salary_period IS NULL OR salary_period IN (
            'year', 'month', 'week', 'day', 'hour')),
          CONSTRAINT ck_jobs_sponsorship_status CHECK (
            sponsorship_status IN ('available', 'unavailable', 'unknown', 'unstated')),
          CONSTRAINT ck_jobs_sponsorship_evidence CHECK (
            CASE WHEN sponsorship_status IN ('available', 'unavailable')
              THEN sponsorship_evidence_quote IS NOT NULL
                AND char_length(sponsorship_evidence_quote) <= 500
                AND sponsorship_evidence_url IS NOT NULL
                AND sponsorship_evidence_url ~ '^https://'
              ELSE sponsorship_evidence_quote IS NULL AND sponsorship_evidence_url IS NULL
            END),
          CONSTRAINT ck_jobs_raw_hash CHECK (length(raw_hash) = 32),
          CONSTRAINT ck_jobs_raw_description_sha256 CHECK (
            raw_description_sha256 IS NULL OR length(raw_description_sha256) = 32),
          CONSTRAINT ck_jobs_missed_refreshes CHECK (missed_refreshes >= 0),
          CONSTRAINT ck_jobs_description_text CHECK (
            description_text IS NULL OR char_length(description_text) <= 200000)
        )
        """
    )
    for statement in (
        "CREATE INDEX ix_jobs_search_tsv ON public.jobs USING gin (search_tsv)",
        "CREATE INDEX ix_jobs_posted ON public.jobs "
        "((coalesce(posted_at, fetched_at)) DESC, id DESC)",
        "CREATE INDEX ix_jobs_company_lower ON public.jobs (lower(company))",
        "CREATE INDEX ix_jobs_arrangement ON public.jobs (work_arrangement)",
        "CREATE INDEX ix_jobs_dedup ON public.jobs (dedup_key)",
        "CREATE INDEX ix_jobs_visible ON public.jobs (source_id, last_seen_at DESC)",
    ):
        # migration-lint: allow index-not-concurrent -- table created empty in this revision
        op.execute(statement)
    op.execute(
        """
        CREATE TABLE public.job_tombstones (
          id uuid NOT NULL,
          source_id uuid NOT NULL,
          source_job_id text NOT NULL,
          canonical_url_hash bytea NULL,
          reason text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          created_by uuid NULL,
          CONSTRAINT pk_job_tombstones PRIMARY KEY (id),
          CONSTRAINT fk_job_tombstones_source_id_sources FOREIGN KEY (source_id)
            REFERENCES public.sources (id),
          CONSTRAINT uq_job_tombstones_source_id_source_job_id UNIQUE (source_id, source_job_id),
          CONSTRAINT ck_job_tombstones_reason CHECK (char_length(reason) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.job_user_states (
          user_id uuid NOT NULL,
          job_id uuid NOT NULL,
          saved_at timestamptz NULL,
          dismissed_at timestamptz NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_job_user_states PRIMARY KEY (user_id, job_id),
          CONSTRAINT fk_job_user_states_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT fk_job_user_states_job_id_jobs FOREIGN KEY (job_id)
            REFERENCES public.jobs (id) ON DELETE CASCADE,
          CONSTRAINT ck_job_user_states_exclusive CHECK (
            NOT (saved_at IS NOT NULL AND dismissed_at IS NOT NULL))
        )
        """
    )
    for statement in (
        "CREATE INDEX ix_job_user_states_saved ON public.job_user_states "
        "(user_id, saved_at DESC) WHERE saved_at IS NOT NULL",
        "CREATE INDEX ix_job_user_states_dismissed ON public.job_user_states "
        "(user_id) WHERE dismissed_at IS NOT NULL",
    ):
        # migration-lint: allow index-not-concurrent -- table created empty in this revision
        op.execute(statement)
    op.execute(
        """
        CREATE TABLE public.job_reports (
          id uuid NOT NULL,
          user_id uuid NOT NULL,
          job_id uuid NOT NULL,
          reason text NOT NULL,
          note text NULL,
          status text NOT NULL DEFAULT 'open',
          resolved_by_principal uuid NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          resolved_at timestamptz NULL,
          CONSTRAINT pk_job_reports PRIMARY KEY (id),
          CONSTRAINT fk_job_reports_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT fk_job_reports_job_id_jobs FOREIGN KEY (job_id)
            REFERENCES public.jobs (id),
          CONSTRAINT ck_job_reports_reason CHECK (
            reason IN ('expired', 'inaccurate', 'spam', 'offensive', 'other')),
          CONSTRAINT ck_job_reports_note CHECK (note IS NULL OR char_length(note) <= 1000),
          CONSTRAINT ck_job_reports_status CHECK (status IN ('open', 'resolved', 'dismissed'))
        )
        """
    )
    for statement in (
        "CREATE INDEX ix_job_reports_status_created_at ON public.job_reports (status, created_at)",
        "CREATE INDEX ix_job_reports_user_id ON public.job_reports (user_id)",
        "CREATE UNIQUE INDEX uq_job_reports_open ON public.job_reports (user_id, job_id) "
        "WHERE status = 'open'",
    ):
        # migration-lint: allow index-not-concurrent -- table created empty in this revision
        op.execute(statement)
    op.execute(
        """
        CREATE TABLE public.match_results (
          user_id uuid NOT NULL,
          job_id uuid NOT NULL,
          algo_version text NOT NULL,
          profile_revision integer NOT NULL,
          job_raw_hash bytea NOT NULL,
          fit_score numeric(5, 2) NULL,
          components jsonb NOT NULL DEFAULT '[]',
          eligibility jsonb NOT NULL DEFAULT '{}',
          computed_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_match_results PRIMARY KEY (user_id, job_id, algo_version),
          CONSTRAINT fk_match_results_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT fk_match_results_job_id_jobs FOREIGN KEY (job_id)
            REFERENCES public.jobs (id) ON DELETE CASCADE,
          CONSTRAINT ck_match_results_fit_score CHECK (
            fit_score IS NULL OR (fit_score >= 0 AND fit_score <= 100)),
          CONSTRAINT ck_match_results_algo_version CHECK (char_length(algo_version) <= 40)
        )
        """
    )
    op.execute(_JOBICY_SEED)


def _security() -> None:
    worker_cols = ", ".join(WORKER_SOURCE_COLUMNS)
    grant_app_roles("sources", api=["SELECT"], worker=["SELECT", f"UPDATE ({worker_cols})"])
    grant_owner_role("sources", "admin_owner", ["SELECT", "UPDATE"])
    grant_app_roles("source_runs", api=["SELECT"], worker=["SELECT", "INSERT", "UPDATE"])
    grant_owner_role("source_runs", "purge_owner", ["SELECT (id, status, started_at)", "DELETE"])
    grant_app_roles("jobs", api=["SELECT"], worker=["SELECT", "INSERT", "UPDATE"])
    grant_owner_role("jobs", "admin_owner", ["SELECT", "UPDATE", "DELETE"])
    grant_app_roles("job_tombstones", api=["SELECT"], worker=["SELECT"])
    grant_owner_role("job_tombstones", "admin_owner", ["INSERT"])
    for table in GLOBAL_TABLES:
        block_truncate(table)

    crud = ["SELECT", "INSERT", "UPDATE", "DELETE"]
    grant_app_roles("job_user_states", api=crud, worker=["SELECT"])
    grant_app_roles("match_results", api=crud, worker=crud)
    grant_app_roles("job_reports", api=["SELECT", "INSERT"])
    grant_owner_role("job_reports", "admin_owner", ["SELECT (id, status)"])
    grant_owner_role(
        "job_reports", "admin_owner", ["UPDATE (status, resolved_by_principal, resolved_at)"]
    )
    for table in USER_TABLES:
        grant_owner_role(table, "purge_owner", ["SELECT", "DELETE"])
        enable_user_rls(table)
        owner_policy(table, "purge_owner")
        block_truncate(table)
    owner_policy("job_reports", "admin_owner")

    op.execute(_HOST_CHECK_FN)
    harden_invoker_function("public.jobs_url_host_check()")
    create_trigger(
        "jobs_url_host_check",
        "jobs",
        "BEFORE INSERT OR UPDATE",
        "public.jobs_url_host_check",
    )


def _retention(body: str) -> None:
    # CREATE OR REPLACE keeps owner and EXECUTE grants; the body restates SECURITY DEFINER and
    # the pinned search_path (a replace would otherwise reset them, helpers docstring).
    as_owner("purge_owner", [body])


def upgrade() -> None:
    _create_tables()
    _security()
    _retention(_RETENTION_NEW)


def downgrade() -> None:
    _retention(_RETENTION_OLD)
    for table in reversed(TABLES):
        # migration-lint: allow drop -- downgrade of the revision that created the table
        op.execute(f"DROP TABLE public.{table}")
    op.execute("DROP FUNCTION public.jobs_url_host_check()")
    op.execute("DROP DOMAIN public.safe_https_url")
