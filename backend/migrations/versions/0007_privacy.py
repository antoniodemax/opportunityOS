"""Privacy: deletion requests and the deletion definers (P1-T21).

Revision ID: 0007_privacy
Revises: 0006_jobs_hardening
Create Date: 2026-10-12

DATABASE_SCHEMA 2.1 (grants: ``identity_owner`` INSERT and SELECT (status, status_token_hash,
requested_at) on ``deletion_requests``; ``purge_owner`` SELECT/UPDATE), 2.4 (definer list),
2.6 (lock order), 3.6 (``user_set_status``, ``deletion_status_lookup``), 6.3 (``delete_user``,
``deletion_sla_status``).

- ``deletion_requests`` (class S): keyed by ``user_audit_principal``, not ``user_id``, so the
  row survives the purge; no app role holds any privilege on it.
- ``user_set_status(p_status, p_status_token_hash, p_ctx)`` (identity_owner, EXECUTE app_api,
  reauth proof, self only): the only transition is ``active -> deletion_requested``; revokes
  every session, sets the status, inserts the ``queued`` request and audits
  ``privacy.deletion_requested`` in one transaction. Returns (outcome, request id,
  requested_at).
- ``deletion_status_lookup(p_status_token_hash)`` (identity_owner, EXECUTE app_api): the status
  only, for tokens younger than 60 days.
- ``delete_user(p_request)`` (purge_owner, EXECUTE app_worker): derives the user from the
  request; hourly cap under an advisory transaction lock (review M-1); single-use claim
  with the grace period, no live session, no running job of the user and the 24-hour
  deletion-status mail wait in ONE statement; explicit ordered deletes; cancels the user's
  queued jobs (secret nulled); audits ``privacy.user_deleted`` on the system chain; returns the
  principal hash for the ledger kept outside the database.
- ``deletion_sla_status()`` (purge_owner, EXECUTE app_worker): counts only.

No GUC is read by ``delete_user`` (D6). Downgrade drops the functions and the table.

Amended in place after the T21 review (M-1 advisory lock + purging counted, M-2 job rows of the
user removed, L-1 no running job of the user, L-2 ON CONFLICT DO NOTHING, L-3 completed_at
returned): the revision was never released or applied outside scratch databases.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from migrations.helpers import (
    block_truncate,
    grant_app_roles,
    grant_owner_role,
    harden_definer_function,
)

revision: str = "0007_privacy"
down_revision: str | None = "0006_jobs_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CTX = "public.ctx_proof"

# Every class U/C table of the user, children first; ``users`` last (DATABASE_SCHEMA 6.3
# step 5). Phase 3 prepends approvals, application_versions, application_events,
# applications. The registry-driven test fails when a U/C table is missing here.
DELETE_ORDER: tuple[str, ...] = (
    "match_results",
    "job_reports",
    "job_user_states",
    "profile_links",
    "profile_credentials",
    "profile_projects",
    "profile_educations",
    "profile_experiences",
    "profile_skills",
    "profiles",
    "policy_acceptances",
    "sessions",
    "one_time_tokens",
    "audit_principals",
)

_TABLE = """
CREATE TABLE public.deletion_requests (
  id uuid NOT NULL,
  user_audit_principal uuid NOT NULL,
  requested_at timestamptz NOT NULL,
  status text NOT NULL DEFAULT 'queued',
  status_token_hash bytea NOT NULL,
  completed_at timestamptz NULL,
  CONSTRAINT pk_deletion_requests PRIMARY KEY (id),
  CONSTRAINT uq_deletion_requests_status_token_hash UNIQUE (status_token_hash),
  CONSTRAINT ck_deletion_requests_status CHECK (
    status IN ('queued', 'purging', 'completed', 'failed', 'cancelled')),
  CONSTRAINT ck_deletion_requests_token_hash CHECK (octet_length(status_token_hash) = 32),
  CONSTRAINT ck_deletion_requests_completed CHECK (
    (status = 'completed') = (completed_at IS NOT NULL))
)
"""

_USER_SET_STATUS_SIG = f"public.user_set_status(text, bytea, {CTX})"
_USER_SET_STATUS = r"""
CREATE FUNCTION public.user_set_status(
  p_status text, p_status_token_hash bytea, p_ctx public.ctx_proof
) RETURNS TABLE (o_outcome text, o_request_id uuid, o_requested_at timestamptz)
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_principal uuid;
  v_status text;
  v_id uuid := pg_catalog.gen_random_uuid();
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  IF p_status_token_hash IS NULL OR pg_catalog.octet_length(p_status_token_hash) <> 32 THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::timestamptz;
    RETURN;
  END IF;
  IF public.ctx_verify(p_ctx, 'user_set_status', 'reauth', NULL, NULL,
       ARRAY[p_status, pg_catalog.encode(p_status_token_hash, 'hex')]) IS NOT TRUE THEN
    RETURN QUERY SELECT 'denied'::text, NULL::uuid, NULL::timestamptz;
    RETURN;
  END IF;
  -- Self only (H-2): the target is the proof-bound principal, never a parameter.
  v_uid := pg_catalog.current_setting('app.user_id', true)::uuid;
  IF p_status IS DISTINCT FROM 'deletion_requested' THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::timestamptz;
    RETURN;
  END IF;
  SELECT u.status, u.audit_principal_id INTO v_status, v_principal
    FROM public.users u WHERE u.id = v_uid;
  IF v_status IS DISTINCT FROM 'active' THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::timestamptz;
    RETURN;
  END IF;
  -- Lock order (2.6): inserting the request is exempt; then sessions, then users.
  -- Review L-2: a concurrent second request waits on the open-request unique index and then
  -- conflicts; DO NOTHING (no conflict target: identity_owner cannot read the arbiter column)
  -- turns it into 'invalid' (409) instead of a unique violation (500).
  INSERT INTO public.deletion_requests (id, user_audit_principal, requested_at, status,
                                        status_token_hash)
  VALUES (v_id, v_principal, v_now, 'queued', p_status_token_hash)
  ON CONFLICT DO NOTHING;
  IF NOT FOUND THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::timestamptz;
    RETURN;
  END IF;
  UPDATE public.sessions s SET revoked_at = v_now
   WHERE s.user_id = v_uid AND s.revoked_at IS NULL;
  UPDATE public.users u SET status = 'deletion_requested', deletion_requested_at = v_now,
         updated_at = v_now
   WHERE u.id = v_uid AND u.status = 'active';
  PERFORM public.audit_append_identity(v_uid, 'privacy.deletion_requested', 'success',
    'deletion_request', v_id, NULL,
    pg_catalog.jsonb_build_object('deletion_request_id', v_id::text));
  RETURN QUERY SELECT 'ok'::text, v_id, v_now;
END
$$
"""

_LOOKUP_SIG = "public.deletion_status_lookup(bytea)"
_LOOKUP = r"""
CREATE FUNCTION public.deletion_status_lookup(p_status_token_hash bytea) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT d.status FROM public.deletion_requests d
   WHERE d.status_token_hash = p_status_token_hash
     AND d.requested_at > pg_catalog.clock_timestamp() - interval '60 days'
$$
"""

_DELETE_USER_SIG = "public.delete_user(uuid)"
# pg_advisory_xact_lock key serializing delete_user (review M-1); no other code uses it.
PURGE_LOCK_KEY = 7_021_000_001


def _delete_user_sql() -> str:
    deletes = "\n".join(
        # S608: reviewed table constants only; no runtime value reaches this string.
        f"  DELETE FROM public.{t} x WHERE x.user_id = v_uid;"  # noqa: S608
        for t in DELETE_ORDER
    )
    return rf"""
CREATE FUNCTION public.delete_user(p_request uuid)
RETURNS TABLE (outcome text, principal_hash bytea, completed_at timestamptz)
LANGUAGE plpgsql AS $$
DECLARE
  v_principal uuid;
  v_uid uuid;
  v_grace integer;
  v_max integer;
  v_done integer;
  v_claimed uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  -- 1. Resolve without locks: the request, then its user (no user id parameter, H-2).
  SELECT d.user_audit_principal INTO v_principal
    FROM public.deletion_requests d WHERE d.id = p_request;
  IF v_principal IS NULL THEN
    RETURN QUERY SELECT 'not_eligible'::text, NULL::bytea, NULL::timestamptz;
    RETURN;
  END IF;
  SELECT u.id INTO v_uid FROM public.users u WHERE u.audit_principal_id = v_principal;
  IF v_uid IS NULL THEN
    RETURN QUERY SELECT 'not_eligible'::text, NULL::bytea, NULL::timestamptz;
    RETURN;
  END IF;
  -- 2. applications lock: Phase 3 (no table yet).
  SELECT s.deletion_grace_minutes, s.deletion_max_per_hour INTO v_grace, v_max
    FROM public.system_settings s WHERE s.id;
  -- 3. Hourly cap: at most deletion_max_per_hour completions in any trailing hour. Review M-1:
  -- concurrent purges serialize on one transaction-level advisory lock (constant key) BEFORE
  -- counting, so each sees the others' committed completions; purging rows count too.
  PERFORM pg_catalog.pg_advisory_xact_lock({PURGE_LOCK_KEY});
  v_now := pg_catalog.clock_timestamp();
  SELECT pg_catalog.count(*) INTO v_done FROM public.deletion_requests d
   WHERE d.status = 'purging'
      OR (d.status = 'completed' AND d.completed_at > v_now - interval '1 hour');
  IF v_done >= v_max THEN
    RETURN QUERY SELECT 'rate_limited'::text, NULL::bytea, NULL::timestamptz;
    RETURN;
  END IF;
  -- 4. Single-use claim with every precondition re-verified in ONE statement.
  UPDATE public.deletion_requests d SET status = 'purging'
   WHERE d.id = p_request AND d.status = 'queued'
     AND d.requested_at <= v_now - pg_catalog.make_interval(mins => v_grace)
     AND EXISTS (SELECT 1 FROM public.users u
                  WHERE u.id = v_uid AND u.audit_principal_id = d.user_audit_principal
                    AND u.status = 'deletion_requested')
     AND NOT EXISTS (SELECT 1 FROM public.sessions s
                      WHERE s.user_id = v_uid AND s.revoked_at IS NULL)
     -- review L-1: no job of the user may be mid-flight
     AND NOT EXISTS (SELECT 1 FROM public.background_jobs j
                      WHERE j.status = 'running' AND j.payload->>'user_id' = v_uid::text)
     AND (NOT EXISTS (SELECT 1 FROM public.background_jobs j
                       WHERE j.type = 'send_email' AND j.status IN ('queued', 'running')
                         AND j.payload->>'template' = 'deletion_status'
                         AND j.payload->>'deletion_request_id' = p_request::text)
          OR d.requested_at <= v_now - interval '24 hours')
  RETURNING d.id INTO v_claimed;
  IF v_claimed IS NULL THEN
    RETURN QUERY SELECT 'not_eligible'::text, NULL::bytea, NULL::timestamptz;
    RETURN;
  END IF;
  -- 5. Explicit ordered deletes (registry U/C tables), then the user.
{deletes}
  DELETE FROM public.users u WHERE u.id = v_uid;
  UPDATE public.background_jobs j
     SET status = 'cancelled', sealed_secret = NULL, finished_at = v_now
   WHERE j.status = 'queued' AND j.payload->>'user_id' = v_uid::text;
  -- Review M-2: no job row may keep the user id (or the request id next to it) after the
  -- purge; the user's terminal and just-cancelled rows are removed (no running row exists,
  -- step 4). The worker guard allowlists purge_owner.
  DELETE FROM public.background_jobs j
   WHERE j.status IN ('succeeded', 'dead', 'cancelled') AND j.payload->>'user_id' = v_uid::text;
  -- 6. Complete, audit on the system chain (last lock), return the ledger hash.
  UPDATE public.deletion_requests d SET status = 'completed', completed_at = v_now
   WHERE d.id = p_request;
  PERFORM public.audit_append_purge('privacy.user_deleted', 'success', 'deletion_request',
    p_request, NULL, pg_catalog.jsonb_build_object('deletion_request_id', p_request::text));
  RETURN QUERY SELECT 'completed'::text,
    pg_catalog.sha256(pg_catalog.convert_to(v_principal::text, 'UTF8')), v_now;
END
$$
"""  # noqa: S608 - reviewed constants only


_SLA_SIG = "public.deletion_sla_status()"
_SLA = r"""
CREATE FUNCTION public.deletion_sla_status()
RETURNS TABLE (queued_overdue integer, purging_stuck integer, failed integer)
LANGUAGE sql STABLE AS $$
  SELECT
    pg_catalog.count(*) FILTER (WHERE d.status = 'queued' AND d.requested_at <
      pg_catalog.clock_timestamp() - pg_catalog.make_interval(mins => s.deletion_grace_minutes)
      - interval '24 hours')::integer,
    -- purging is set and completed in one transaction, so a committed purging row means a
    -- crash or tampering; there is no claim timestamp, so the hour is measured from the end
    -- of the grace period.
    pg_catalog.count(*) FILTER (WHERE d.status = 'purging' AND d.requested_at <
      pg_catalog.clock_timestamp() - pg_catalog.make_interval(mins => s.deletion_grace_minutes)
      - interval '1 hour')::integer,
    pg_catalog.count(*) FILTER (WHERE d.status = 'failed')::integer
  FROM public.system_settings s LEFT JOIN public.deletion_requests d ON true
  WHERE s.id
$$
"""

DEFINERS: tuple[tuple[str, str, str, list[str]], ...] = (
    (_USER_SET_STATUS_SIG, _USER_SET_STATUS, "identity_owner", ["app_api"]),
    (_LOOKUP_SIG, _LOOKUP, "identity_owner", ["app_api"]),
    (_DELETE_USER_SIG, _delete_user_sql(), "purge_owner", ["app_worker"]),
    (_SLA_SIG, _SLA, "purge_owner", ["app_worker"]),
)


def upgrade() -> None:
    op.execute(_TABLE)
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE UNIQUE INDEX uq_deletion_requests_open ON public.deletion_requests "
        "(user_audit_principal) WHERE status IN ('queued', 'purging')"
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE INDEX ix_deletion_requests_status ON public.deletion_requests "
        "(status, completed_at)"
    )
    grant_app_roles("deletion_requests")  # no app-role privilege at all (2.1)
    grant_owner_role(
        "deletion_requests",
        "identity_owner",
        ["INSERT", "SELECT (status, status_token_hash, requested_at)"],
    )
    grant_owner_role("deletion_requests", "purge_owner", ["SELECT", "UPDATE"])
    block_truncate("deletion_requests")
    for signature, sql, owner, grantees in DEFINERS:
        op.execute(sql)
        harden_definer_function(signature, owner, grantees)


def downgrade() -> None:
    for signature, _sql, _owner, _grantees in reversed(DEFINERS):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP TABLE public.deletion_requests")
