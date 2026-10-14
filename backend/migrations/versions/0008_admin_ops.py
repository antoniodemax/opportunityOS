"""Owner-CLI admin operations: ``cli_*`` definers and the admin job-reports view (P1-T22A).

Revision ID: 0008_admin_ops
Revises: 0007_privacy
Create Date: 2026-10-13

IMPLEMENTATION_PLAN P1-T22A (M-11), DATABASE_SCHEMA 2.1 (owner-role grants), 2.4 (definer
template and list), 5.1 (kill switch, host edits), 5.4 (takedown), 5.6 (``admin_job_reports_v``),
6.1 (dead-letter requeue), 6.3 (deletion cancel, ledger replay), 11 rule 7 (owner CLI).

Every function below is a SECURITY DEFINER owned by a NOLOGIN owner role, ``search_path =
pg_catalog, pg_temp``, EXECUTE revoked from PUBLIC and granted to ``app_migrator`` ONLY (the
owner CLI; never ``app_api``/``app_worker``). The functions take no context proof: the caller is
the owner on their machine (D8, CLI-only administration until admin TOTP). They do the data
change and return what the CLI needs for the audit event; the CLI appends that event through
``audit_append_cli`` in the SAME transaction (only ``app_migrator`` may execute that wrapper,
so a definer owned by an owner role cannot call it). The P1-T22 HTTP definers (``admin_*`` with
an ``admin_reauth`` proof, owned by ``admin_owner``) can call the admin_owner functions here as
their owner, so both paths share one implementation.

admin_owner:
- ``cli_source_set_enabled(key, enabled)``: the kill switch; enabling is still refused by
  ``ck_sources_enable_complete`` (the exception propagates; nothing changes).
- ``cli_source_set_hosts(key, old_allowed, old_listing, new_allowed, new_listing)``: applies a
  host-list edit only if the register still holds ``old_*`` (the CLI's confirm token binds the
  same state); revalidates every host; sets ``enabled=false``, ``owner_decision='pending'``.
- ``cli_job_takedown(job, reason)``: tombstone always; delete when nothing references the job,
  otherwise scrub and hide (5.4). The job row is locked first, so a concurrent save waits.
- ``cli_report_resolve(report, status)`` and ``cli_job_reports_list(status, limit)`` (reads the
  ``security_invoker`` view ``admin_job_reports_v``: no reporter identity).
- ``cli_queue_retry(job)``: ``dead -> queued``, attempts reset, ``sealed_secret`` never restored.
identity_owner:
- ``cli_user_set_suspended(email_normalized, suspend)`` (revokes every session on suspend) and
  ``cli_user_revoke_sessions(email_normalized)``.
purge_owner:
- ``cli_deletion_cancel(request)``: only while ``queued``; the user goes back to ``active`` and
  the request's queued ``delete_account`` job is cancelled.
- ``cli_deletion_replay(principal_hash, request)``: restore runbook; re-deletes a principal
  listed in the out-of-database ledger (same ordered deletes as ``delete_user``, no grace, no
  hourly cap, same advisory lock); skips a request that is ``cancelled`` in the restored
  database; ``absent`` when the principal no longer exists (idempotent); ``busy`` while a job
  of the user is running.

Security-review additions (T22A review, before first commit):
- ``jobs_tombstone_guard`` (invoker trigger, AFTER INSERT on ``jobs``, ENABLE ALWAYS): refuses
  a tombstoned ``(source_id, source_job_id)`` with SQLSTATE OS409 (L-1). AFTER, so an
  ingestion insert that waited on a takedown's uncommitted delete re-checks with a fresh
  snapshot; ingestion maps OS409 to ``tombstoned``.
- ``cli_queue_retry`` also clears ``finished_at``, ``locked_by``, ``locked_until``,
  ``claimed_at`` (L-2; admin_owner UPDATE on those columns).
- ``cli_deletion_replay`` returns ``mismatch`` when the entry's request id names another
  principal (L-4); ``cli_deletion_present(bytea[])`` (purge_owner, EXECUTE app_migrator) counts
  ledger principals still present for the replay confirmation (M-1).
- ``deletion_request_state(uuid)`` (purge_owner, EXECUTE app_worker): status only, so the
  ``delete_account`` handler finishes a cancelled/completed request instead of retrying (L-5).

New grants: admin_owner SELECT (job_id) on ``job_user_states``/``match_results`` (+ owner RLS
policies) and SELECT (job_id, reason, note, created_at, resolved_at) on ``job_reports`` and
SELECT on the view; purge_owner UPDATE (status, deletion_requested_at, updated_at) on ``users``.
Downgrade drops the functions, the view, the policies and revokes the grants.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from migrations.helpers import (
    create_trigger,
    create_view,
    grant_app_roles,
    grant_owner_role,
    harden_definer_function,
    harden_invoker_function,
    owner_policy,
)

revision: str = "0008_admin_ops"
down_revision: str | None = "0007_privacy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Same constant as 0007 ``PURGE_LOCK_KEY``: replay serializes with delete_user.
PURGE_LOCK_KEY = 7_021_000_001

# Same order as 0007 ``DELETE_ORDER`` (DATABASE_SCHEMA 6.3 step 5); a test asserts both cover
# every class U/C table of the registry.
REPLAY_DELETE_ORDER: tuple[str, ...] = (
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

# Lower-case LDH host, >= 2 labels, alphabetic TLD (mirrors app.cli_admin.HOST_RE).
HOST_RE = (
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.[a-z]([a-z0-9-]{0,61}[a-z0-9])?$"
)
REASON_RE = r"^[a-z][a-z0-9_]{0,63}$"

_VIEW = (
    "SELECT r.id AS report_id, r.job_id, r.reason, r.status, r.created_at, r.resolved_at, "
    "pg_catalog.left(r.note, 1000) AS note FROM public.job_reports r"
)

_SET_ENABLED = r"""
CREATE FUNCTION public.cli_source_set_enabled(p_key text, p_enabled boolean)
RETURNS TABLE (o_outcome text, o_source_id uuid, o_was_enabled boolean)
LANGUAGE plpgsql AS $$
DECLARE
  v_id uuid;
  v_was boolean;
BEGIN
  SELECT s.id, s.enabled INTO v_id, v_was FROM public.sources s WHERE s.key = p_key FOR UPDATE;
  IF v_id IS NULL OR p_enabled IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::boolean;
    RETURN;
  END IF;
  -- ck_sources_enable_complete refuses an incomplete or unapproved entry (raises 23514).
  UPDATE public.sources s SET enabled = p_enabled, updated_at = pg_catalog.clock_timestamp()
   WHERE s.id = v_id;
  RETURN QUERY SELECT 'ok'::text, v_id, v_was;
END
$$
"""


def _hosts_ok(arg: str) -> str:
    return (
        # S608: reviewed constants only (argument names and HOST_RE), no runtime value.
        f"(pg_catalog.cardinality({arg}) BETWEEN 1 AND 20 AND NOT EXISTS ("  # noqa: S608
        f"SELECT 1 FROM pg_catalog.unnest({arg}) AS h WHERE h IS NULL "
        f"OR pg_catalog.char_length(h) > 253 OR h !~ '{HOST_RE}'))"
    )


_SET_HOSTS = rf"""
CREATE FUNCTION public.cli_source_set_hosts(
  p_key text, p_old_allowed text[], p_old_listing text[], p_new_allowed text[],
  p_new_listing text[]
) RETURNS TABLE (o_outcome text, o_source_id uuid)
LANGUAGE plpgsql AS $$
DECLARE
  v_id uuid;
BEGIN
  IF p_new_allowed IS NULL OR p_new_listing IS NULL
     OR NOT {_hosts_ok("p_new_allowed")} OR NOT {_hosts_ok("p_new_listing")} THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::uuid;
    RETURN;
  END IF;
  UPDATE public.sources s
     SET allowed_hosts = p_new_allowed, listing_hosts = p_new_listing, enabled = false,
         owner_decision = 'pending', owner_decision_on = NULL,
         updated_at = pg_catalog.clock_timestamp()
   WHERE s.key = p_key AND s.allowed_hosts = p_old_allowed AND s.listing_hosts = p_old_listing
  RETURNING s.id INTO v_id;
  IF v_id IS NULL THEN
    RETURN QUERY SELECT 'stale'::text, NULL::uuid;
    RETURN;
  END IF;
  RETURN QUERY SELECT 'ok'::text, v_id;
END
$$
"""  # noqa: S608 - reviewed constants only

_TAKEDOWN = rf"""
CREATE FUNCTION public.cli_job_takedown(p_job uuid, p_reason text)
RETURNS TABLE (o_outcome text, o_mode text, o_source_id uuid)
LANGUAGE plpgsql AS $$
DECLARE
  v_source uuid;
  v_sjid text;
  v_url text;
  v_apply text;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  IF p_reason IS NULL OR p_reason !~ '{REASON_RE}' THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::text, NULL::uuid;
    RETURN;
  END IF;
  -- Lock the job first: a concurrent save/report (FK KEY SHARE lock) waits for this
  -- transaction, so the reference check below cannot miss a committed reference.
  SELECT j.source_id, j.source_job_id, j.canonical_url, j.apply_url
    INTO v_source, v_sjid, v_url, v_apply
    FROM public.jobs j WHERE j.id = p_job FOR UPDATE;
  IF v_source IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::text, NULL::uuid;
    RETURN;
  END IF;
  -- Tombstone always (ingestion never recreates the pair); no conflict target: admin_owner
  -- cannot read the arbiter columns, and an existing tombstone is the desired state.
  INSERT INTO public.job_tombstones (id, source_id, source_job_id, canonical_url_hash, reason,
                                     created_at, created_by)
  VALUES (pg_catalog.gen_random_uuid(), v_source, v_sjid,
          pg_catalog.sha256(pg_catalog.convert_to(v_url, 'UTF8')), p_reason, v_now, NULL)
  ON CONFLICT DO NOTHING;
  IF NOT EXISTS (SELECT 1 FROM public.job_user_states s WHERE s.job_id = p_job)
     AND NOT EXISTS (SELECT 1 FROM public.match_results m WHERE m.job_id = p_job)
     AND NOT EXISTS (SELECT 1 FROM public.job_reports r WHERE r.job_id = p_job) THEN
    DELETE FROM public.jobs j WHERE j.id = p_job;
    RETURN QUERY SELECT 'ok'::text, 'deleted'::text, v_source;
    RETURN;
  END IF;
  -- Scrub and hide: keep id, source_id, source_job_id, title, company, canonical_url.
  UPDATE public.jobs j
     SET taken_down_at = COALESCE(j.taken_down_at, v_now), description_sanitized = NULL,
         description_text = NULL, arrangement_evidence = NULL, locations = '[]'::jsonb,
         work_arrangement = 'unknown', country_restrictions = NULL, employment_type = NULL,
         seniority = NULL, salary_min = NULL, salary_max = NULL, salary_currency = NULL,
         salary_period = NULL, sponsorship_status = 'unstated',
         sponsorship_evidence_quote = NULL, sponsorship_evidence_url = NULL,
         raw_description_sha256 = NULL, updated_at = v_now
   WHERE j.id = p_job;
  IF v_apply IS NOT NULL THEN
    UPDATE public.jobs j SET apply_url = NULL WHERE j.id = p_job;
  END IF;
  RETURN QUERY SELECT 'ok'::text, 'scrubbed'::text, v_source;
END
$$
"""  # noqa: S608 - reviewed constants only

_REPORT_RESOLVE = r"""
CREATE FUNCTION public.cli_report_resolve(p_report uuid, p_status text)
RETURNS TABLE (o_outcome text, o_from_status text)
LANGUAGE plpgsql AS $$
DECLARE
  v_status text;
BEGIN
  IF p_status IS NULL OR p_status NOT IN ('resolved', 'dismissed') THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::text;
    RETURN;
  END IF;
  SELECT r.status INTO v_status FROM public.job_reports r WHERE r.id = p_report FOR UPDATE;
  IF v_status IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::text;
    RETURN;
  END IF;
  IF v_status <> 'open' THEN
    RETURN QUERY SELECT 'not_open'::text, v_status;
    RETURN;
  END IF;
  UPDATE public.job_reports r
     SET status = p_status, resolved_at = pg_catalog.clock_timestamp(),
         resolved_by_principal = NULL
   WHERE r.id = p_report;
  RETURN QUERY SELECT 'ok'::text, v_status;
END
$$
"""

_REPORTS_LIST = r"""
CREATE FUNCTION public.cli_job_reports_list(p_status text, p_limit integer)
RETURNS TABLE (report_id uuid, job_id uuid, reason text, status text, created_at timestamptz,
               resolved_at timestamptz, note text)
LANGUAGE sql STABLE AS $$
  SELECT v.report_id, v.job_id, v.reason, v.status, v.created_at, v.resolved_at, v.note
    FROM public.admin_job_reports_v v
   WHERE v.status = p_status
   ORDER BY v.created_at, v.report_id
   LIMIT LEAST(GREATEST(COALESCE(p_limit, 50), 1), 500)
$$
"""

_QUEUE_RETRY = r"""
CREATE FUNCTION public.cli_queue_retry(p_job uuid)
RETURNS TABLE (o_outcome text, o_type text, o_attempts integer)
LANGUAGE plpgsql AS $$
DECLARE
  v_type text;
  v_status text;
  v_attempts integer;
BEGIN
  SELECT j.type, j.status, j.attempts INTO v_type, v_status, v_attempts
    FROM public.background_jobs j WHERE j.id = p_job FOR UPDATE;
  IF v_type IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::text, NULL::integer;
    RETURN;
  END IF;
  IF v_status <> 'dead' THEN
    RETURN QUERY SELECT 'not_dead'::text, v_type, v_attempts;
    RETURN;
  END IF;
  BEGIN
    -- sealed_secret stays NULL (terminal rows have none): a requeued send_email fails closed.
    UPDATE public.background_jobs j
       SET status = 'queued', run_at = pg_catalog.clock_timestamp(), attempts = 0,
           last_error = NULL, finished_at = NULL, locked_by = NULL, locked_until = NULL,
           claimed_at = NULL
     WHERE j.id = p_job AND j.status = 'dead';
  EXCEPTION WHEN unique_violation THEN
    -- uq_jobs_dedupe: a live job with the same dedupe key already exists
    RETURN QUERY SELECT 'conflict'::text, v_type, v_attempts;
    RETURN;
  END;
  RETURN QUERY SELECT 'ok'::text, v_type, v_attempts;
END
$$
"""

_SET_SUSPENDED = r"""
CREATE FUNCTION public.cli_user_set_suspended(p_email_normalized text, p_suspend boolean)
RETURNS TABLE (o_outcome text, o_user_id uuid, o_from_status text, o_revoked integer)
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_status text;
  v_n integer := 0;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  SELECT u.id, u.status INTO v_uid, v_status FROM public.users u
   WHERE u.email_normalized = p_email_normalized FOR UPDATE;
  IF v_uid IS NULL OR p_suspend IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text, 0;
    RETURN;
  END IF;
  IF p_suspend AND v_status <> 'active' THEN
    RETURN QUERY SELECT 'not_active'::text, v_uid, v_status, 0;
    RETURN;
  END IF;
  IF NOT p_suspend AND v_status <> 'suspended' THEN
    RETURN QUERY SELECT 'not_suspended'::text, v_uid, v_status, 0;
    RETURN;
  END IF;
  IF p_suspend THEN
    UPDATE public.sessions s SET revoked_at = v_now
     WHERE s.user_id = v_uid AND s.revoked_at IS NULL;
    GET DIAGNOSTICS v_n = ROW_COUNT;
  END IF;
  UPDATE public.users u
     SET status = CASE WHEN p_suspend THEN 'suspended' ELSE 'active' END, updated_at = v_now
   WHERE u.id = v_uid;
  RETURN QUERY SELECT 'ok'::text, v_uid, v_status, v_n;
END
$$
"""

_REVOKE_SESSIONS = r"""
CREATE FUNCTION public.cli_user_revoke_sessions(p_email_normalized text)
RETURNS TABLE (o_outcome text, o_user_id uuid, o_revoked integer)
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_n integer := 0;
BEGIN
  SELECT u.id INTO v_uid FROM public.users u WHERE u.email_normalized = p_email_normalized;
  IF v_uid IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::uuid, 0;
    RETURN;
  END IF;
  UPDATE public.sessions s SET revoked_at = pg_catalog.clock_timestamp()
   WHERE s.user_id = v_uid AND s.revoked_at IS NULL;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN QUERY SELECT 'ok'::text, v_uid, v_n;
END
$$
"""

_DELETION_CANCEL = r"""
CREATE FUNCTION public.cli_deletion_cancel(p_request uuid)
RETURNS TABLE (o_outcome text, o_from_status text, o_jobs_cancelled integer)
LANGUAGE plpgsql AS $$
DECLARE
  v_principal uuid;
  v_status text;
  v_n integer := 0;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  -- Row lock on the request: delete_user's claim (UPDATE ... WHERE status = 'queued') waits
  -- and then sees 'cancelled'.
  SELECT d.user_audit_principal, d.status INTO v_principal, v_status
    FROM public.deletion_requests d WHERE d.id = p_request FOR UPDATE;
  IF v_principal IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::text, 0;
    RETURN;
  END IF;
  IF v_status <> 'queued' THEN
    RETURN QUERY SELECT 'not_queued'::text, v_status, 0;
    RETURN;
  END IF;
  UPDATE public.deletion_requests d SET status = 'cancelled' WHERE d.id = p_request;
  UPDATE public.users u SET status = 'active', deletion_requested_at = NULL, updated_at = v_now
   WHERE u.audit_principal_id = v_principal AND u.status = 'deletion_requested';
  UPDATE public.background_jobs j
     SET status = 'cancelled', sealed_secret = NULL, finished_at = v_now
   WHERE j.type = 'delete_account' AND j.status = 'queued'
     AND j.payload->>'deletion_request_id' = p_request::text;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN QUERY SELECT 'ok'::text, v_status, v_n;
END
$$
"""


def _replay_sql() -> str:
    deletes = "\n".join(
        # S608: reviewed table constants only; no runtime value reaches this string.
        f"  DELETE FROM public.{t} x WHERE x.user_id = v_uid;"  # noqa: S608
        for t in REPLAY_DELETE_ORDER
    )
    hashed = "pg_catalog.sha256(pg_catalog.convert_to({}::text, 'UTF8'))"
    return rf"""
CREATE FUNCTION public.cli_deletion_replay(p_principal_hash bytea, p_request uuid)
RETURNS TABLE (o_outcome text)
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_principal uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  IF p_principal_hash IS NULL OR pg_catalog.octet_length(p_principal_hash) <> 32 THEN
    RETURN QUERY SELECT 'invalid'::text;
    RETURN;
  END IF;
  PERFORM pg_catalog.pg_advisory_xact_lock({PURGE_LOCK_KEY});
  -- Review L-4: a request id that names ANOTHER principal is refused (corrupt or mixed-up
  -- ledger); nothing is deleted.
  IF p_request IS NOT NULL AND EXISTS (
       SELECT 1 FROM public.deletion_requests d
        WHERE d.id = p_request
          AND {hashed.format("d.user_audit_principal")} <> p_principal_hash) THEN
    RETURN QUERY SELECT 'mismatch'::text;
    RETURN;
  END IF;
  -- A request the owner cancelled (restored database) is never replayed.
  IF p_request IS NOT NULL AND EXISTS (
       SELECT 1 FROM public.deletion_requests d
        WHERE d.id = p_request AND d.status = 'cancelled') THEN
    RETURN QUERY SELECT 'skipped_cancelled'::text;
    RETURN;
  END IF;
  SELECT u.id, u.audit_principal_id INTO v_uid, v_principal FROM public.users u
   WHERE {hashed.format("u.audit_principal_id")} = p_principal_hash
   FOR UPDATE;
  IF v_uid IS NULL THEN
    -- Already gone: close any restored open request of that principal (idempotent).
    UPDATE public.deletion_requests d SET status = 'completed', completed_at = v_now
     WHERE d.status IN ('queued', 'purging', 'failed')
       AND {hashed.format("d.user_audit_principal")} = p_principal_hash;
    RETURN QUERY SELECT 'absent'::text;
    RETURN;
  END IF;
  IF EXISTS (SELECT 1 FROM public.background_jobs j
              WHERE j.status = 'running' AND j.payload->>'user_id' = v_uid::text) THEN
    RETURN QUERY SELECT 'busy'::text;
    RETURN;
  END IF;
{deletes}
  DELETE FROM public.users u WHERE u.id = v_uid;
  UPDATE public.background_jobs j
     SET status = 'cancelled', sealed_secret = NULL, finished_at = v_now
   WHERE j.status = 'queued' AND (j.payload->>'user_id' = v_uid::text
     OR (j.type = 'delete_account' AND j.payload->>'deletion_request_id' IN (
           SELECT d.id::text FROM public.deletion_requests d
            WHERE d.user_audit_principal = v_principal)));
  DELETE FROM public.background_jobs j
   WHERE j.status IN ('succeeded', 'dead', 'cancelled') AND j.payload->>'user_id' = v_uid::text;
  UPDATE public.deletion_requests d SET status = 'completed', completed_at = v_now
   WHERE d.user_audit_principal = v_principal AND d.status IN ('queued', 'purging', 'failed');
  RETURN QUERY SELECT 'deleted'::text;
END
$$
"""  # noqa: S608 - reviewed constants only


_PRESENT = r"""
CREATE FUNCTION public.cli_deletion_present(p_hashes bytea[]) RETURNS integer
LANGUAGE sql STABLE AS $$
  SELECT pg_catalog.count(*)::integer FROM public.users u
   WHERE pg_catalog.sha256(pg_catalog.convert_to(u.audit_principal_id::text, 'UTF8'))
         = ANY (p_hashes)
$$
"""

# Review L-5: the worker learns that a request it was asked to purge is closed, so the
# delete_account job finishes instead of retrying 30 times. Status only; no principal.
_REQUEST_STATE_SIG = "public.deletion_request_state(uuid)"
_REQUEST_STATE = r"""
CREATE FUNCTION public.deletion_request_state(p_request uuid) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT d.status FROM public.deletion_requests d WHERE d.id = p_request
$$
"""

# Review L-1: tombstones are authoritative in the database. AFTER INSERT (not BEFORE): an
# ingestion INSERT ... ON CONFLICT that raced a takedown's uncommitted DELETE waits on the
# unique key first; the check then runs with a fresh snapshot (volatile function, READ
# COMMITTED) and sees the committed tombstone. Ingestion maps SQLSTATE OS409 to "tombstoned".
TOMBSTONE_SQLSTATE = "OS409"
_TOMBSTONE_GUARD = rf"""
CREATE FUNCTION public.jobs_tombstone_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.job_tombstones t
              WHERE t.source_id = NEW.source_id AND t.source_job_id = NEW.source_job_id) THEN
    RAISE EXCEPTION 'jobs_tombstone_guard: tombstoned job' USING ERRCODE = '{TOMBSTONE_SQLSTATE}';
  END IF;
  RETURN NEW;
END
$$
"""  # noqa: S608 - reviewed constant only (the SQLSTATE)

DEFINERS: tuple[tuple[str, str, str], ...] = (
    # (signature, sql, owner); EXECUTE app_migrator only
    ("public.cli_source_set_enabled(text, boolean)", _SET_ENABLED, "admin_owner"),
    (
        "public.cli_source_set_hosts(text, text[], text[], text[], text[])",
        _SET_HOSTS,
        "admin_owner",
    ),
    ("public.cli_job_takedown(uuid, text)", _TAKEDOWN, "admin_owner"),
    ("public.cli_report_resolve(uuid, text)", _REPORT_RESOLVE, "admin_owner"),
    ("public.cli_job_reports_list(text, integer)", _REPORTS_LIST, "admin_owner"),
    ("public.cli_queue_retry(uuid)", _QUEUE_RETRY, "admin_owner"),
    ("public.cli_user_set_suspended(text, boolean)", _SET_SUSPENDED, "identity_owner"),
    ("public.cli_user_revoke_sessions(text)", _REVOKE_SESSIONS, "identity_owner"),
    ("public.cli_deletion_cancel(uuid)", _DELETION_CANCEL, "purge_owner"),
    ("public.cli_deletion_replay(bytea, uuid)", _replay_sql(), "purge_owner"),
    ("public.cli_deletion_present(bytea[])", _PRESENT, "purge_owner"),
)

_ADMIN_REPORT_COLUMNS = "job_id, reason, note, created_at, resolved_at"
_PURGE_USER_COLUMNS = "status, deletion_requested_at, updated_at"
# Review L-2: a requeued dead job carries no stale lease or finish time.
_ADMIN_QUEUE_COLUMNS = "finished_at, locked_by, locked_until, claimed_at"


def upgrade() -> None:
    # Grants the definers need (DATABASE_SCHEMA 2.1 owner table), then the view.
    for table in ("job_user_states", "match_results"):
        grant_owner_role(table, "admin_owner", ["SELECT (job_id)"])
        owner_policy(table, "admin_owner")
    grant_owner_role("job_reports", "admin_owner", [f"SELECT ({_ADMIN_REPORT_COLUMNS})"])
    grant_owner_role("users", "purge_owner", [f"UPDATE ({_PURGE_USER_COLUMNS})"])
    grant_owner_role("background_jobs", "admin_owner", [f"UPDATE ({_ADMIN_QUEUE_COLUMNS})"])
    create_view("admin_job_reports_v", _VIEW)
    grant_app_roles("admin_job_reports_v")  # no app-role privilege at all (5.6)
    grant_owner_role("admin_job_reports_v", "admin_owner", ["SELECT"])
    for signature, sql, owner in DEFINERS:
        op.execute(sql)
        harden_definer_function(signature, owner, ["app_migrator"])
    op.execute(_REQUEST_STATE)
    harden_definer_function(_REQUEST_STATE_SIG, "purge_owner", ["app_worker"])
    op.execute(_TOMBSTONE_GUARD)
    harden_invoker_function("public.jobs_tombstone_guard()")
    create_trigger("jobs_tombstone_guard", "jobs", "AFTER INSERT", "public.jobs_tombstone_guard")


def downgrade() -> None:
    op.execute("DROP TRIGGER jobs_tombstone_guard ON public.jobs")
    op.execute("DROP FUNCTION public.jobs_tombstone_guard()")
    op.execute(f"DROP FUNCTION {_REQUEST_STATE_SIG}")
    for signature, _sql, _owner in reversed(DEFINERS):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute(
        f"REVOKE UPDATE ({_ADMIN_QUEUE_COLUMNS}) ON TABLE public.background_jobs FROM admin_owner"
    )
    op.execute("DROP VIEW public.admin_job_reports_v")
    op.execute(f"REVOKE UPDATE ({_PURGE_USER_COLUMNS}) ON TABLE public.users FROM purge_owner")
    op.execute(
        f"REVOKE SELECT ({_ADMIN_REPORT_COLUMNS}) ON TABLE public.job_reports FROM admin_owner"  # noqa: S608
    )
    for table in ("match_results", "job_user_states"):
        op.execute(f"DROP POLICY {table}_admin_owner ON public.{table}")
        op.execute(f"REVOKE SELECT (job_id) ON TABLE public.{table} FROM admin_owner")  # noqa: S608
