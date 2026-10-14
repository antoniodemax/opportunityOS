"""RG5 review fixes: owner-CLI read definers, user_set_status race, deletion-status global
limiter scope, invite scrub on user deletion.

Revision ID: 0009_rg5_fixes
Revises: 0008_admin_ops
Create Date: 2026-10-14

DATABASE_SCHEMA 2.1 (owner-role grants), 2.4 (definer template and list), 2.6 (lock order),
3.5 (rate-limit scopes), 3.6 (``user_set_status``), 3.7 (``registration_invites``), 5.1/5.2
(source health), 6.1 (queue), 6.3 (deletion). Revisions 0001-0008 are frozen by hash; every
change here replaces or adds objects.

1. Owner-CLI reads (RG5 M; FR-ADM-1.1, NFR-OPS-3, NFR-REL-3.2), ``admin_owner`` SECURITY
   DEFINER, EXECUTE ``app_migrator`` only, no context proof (owner CLI, D8):
   - ``cli_source_status()``: per source ``enabled``, ``owner_decision``, ``last_success_at``,
     ``last_error_at``, ``consecutive_failures`` and the newest run's status, outcome, times
     and item counts (never ``error_summary``/``failures``);
   - ``cli_queue_list(p_status, p_limit)``: ``dead``/``queued``/``running`` jobs: id, type,
     status, attempts, max_attempts, ``last_error`` (``Class:CODE`` by CHECK), ``run_at``.
     Never ``payload``, ``dedupe_key`` or ``sealed_secret`` (admin_owner cannot read them).
   New grants: admin_owner ``SELECT (id, source_id, started_at, finished_at, status, outcome,
   items_*)`` on ``source_runs`` and ``SELECT (run_at, last_error)`` on ``background_jobs``.
2. ``user_set_status`` (identity_owner) replaced (RG5 L): the status read stays unlocked (lock
   order 2.6 is ``deletion_requests`` (insert, exempt) -> ``sessions`` -> ``users``, so taking
   the ``users`` row lock first would invert it); instead the guarded ``UPDATE users ... WHERE
   status = 'active'`` must affect exactly one row, else the whole change (request insert,
   session revocation) is rolled back in a subtransaction and ``invalid`` (409) is returned,
   with no audit event. A concurrent CLI suspension that commits in between can therefore no
   longer leave a queued request and an ``ok``.
   The user's unrevoked sessions are locked ``ORDER BY id FOR UPDATE`` before they are revoked
   (2.6 id order for several rows; review L1).
   ``cli_user_set_suspended`` (identity_owner) replaced too (RG5 review L1): the 0008 body
   locked ``users`` first and then updated ``sessions``, the reverse of 2.6, so a suspension
   racing a deletion request could deadlock (40P01). It now resolves the user without a lock,
   locks the user's unrevoked sessions ``ORDER BY id FOR UPDATE`` (suspend only), then the
   ``users`` row ``FOR NO KEY UPDATE``, re-checks the status and only then writes.
3. ``priv_deletion_status_global`` rate-limit scope (RG5 L): added to
   ``ck_rate_limit_buckets_scope`` and to ``rate_limit_hit``'s scope list (limiter_owner); the
   API applies it to ``POST /me/deletion-status`` when per-IP limits are off.
4. ``users_scrub_invites`` (invoker trigger, AFTER DELETE on ``users``, ENABLE ALWAYS; RG5 L):
   deletes ``registration_invites`` rows whose ``email_normalized`` is the deleted user's, so
   neither ``delete_user`` nor the ledger replay leaves the address behind in a consumed
   invite. purge_owner gains ``SELECT (email_normalized)`` and ``DELETE`` on
   ``registration_invites`` (the trigger runs as the deleting definer's owner).

Downgrade restores the 0003/0007/0008 function bodies and the 0003 scope CHECK (deleting buckets of
the new scope first), drops the trigger and the read definers and revokes the grants.
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence

from alembic import op
from migrations.helpers import (
    as_owner,
    create_trigger,
    grant_owner_role,
    harden_definer_function,
    harden_invoker_function,
)

revision: str = "0009_rg5_fixes"
down_revision: str | None = "0008_admin_ops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_identity = importlib.import_module("migrations.versions.0003_identity")
_privacy = importlib.import_module("migrations.versions.0007_privacy")
_admin_ops = importlib.import_module("migrations.versions.0008_admin_ops")

DEFINER_HEADER = "SECURITY DEFINER SET search_path = pg_catalog, pg_temp"

# --- 1. owner-CLI read definers -----------------------------------------------------------------

_RUN_COLUMNS = (
    "id, source_id, started_at, finished_at, status, outcome, items_fetched, items_upserted, "
    "items_unchanged, items_quarantined"
)
_QUEUE_COLUMNS = "run_at, last_error"
QUEUE_STATUSES: tuple[str, ...] = ("dead", "queued", "running")

_SOURCE_STATUS = r"""
CREATE FUNCTION public.cli_source_status()
RETURNS TABLE (key text, enabled boolean, owner_decision text, last_success_at timestamptz,
               last_error_at timestamptz, consecutive_failures integer, run_status text,
               run_outcome text, run_started_at timestamptz, run_finished_at timestamptz,
               items_fetched integer, items_upserted integer, items_unchanged integer,
               items_quarantined integer)
LANGUAGE sql STABLE AS $$
  SELECT s.key, s.enabled, s.owner_decision, s.last_success_at, s.last_error_at,
         s.consecutive_failures, r.status, r.outcome, r.started_at, r.finished_at,
         r.items_fetched, r.items_upserted, r.items_unchanged, r.items_quarantined
    FROM public.sources s
    LEFT JOIN (
      SELECT DISTINCT ON (x.source_id) x.source_id, x.status, x.outcome, x.started_at,
             x.finished_at, x.items_fetched, x.items_upserted, x.items_unchanged,
             x.items_quarantined
        FROM public.source_runs x
       ORDER BY x.source_id, x.started_at DESC, x.id DESC) r ON r.source_id = s.id
   ORDER BY s.key
$$
"""

_QUEUE_LIST = rf"""
CREATE FUNCTION public.cli_queue_list(p_status text, p_limit integer)
RETURNS TABLE (job_id uuid, job_type text, status text, attempts integer, max_attempts integer,
               last_error text, run_at timestamptz)
LANGUAGE sql STABLE AS $$
  SELECT j.id, j.type, j.status, j.attempts, j.max_attempts, j.last_error, j.run_at
    FROM public.background_jobs j
   WHERE j.status = p_status AND p_status IN {_identity._in(QUEUE_STATUSES)}
   ORDER BY j.run_at, j.id
   LIMIT LEAST(GREATEST(COALESCE(p_limit, 50), 1), 500)
$$
"""  # noqa: S608 - reviewed constants only

READ_DEFINERS: tuple[tuple[str, str], ...] = (
    ("public.cli_source_status()", _SOURCE_STATUS),
    ("public.cli_queue_list(text, integer)", _QUEUE_LIST),
)

# --- 2. user_set_status: no request and no ``ok`` unless the status really changed -------------

# SQLSTATE raised and caught inside user_set_status only (never reaches a caller).
RACE_SQLSTATE = "OS412"

_USER_SET_STATUS = rf"""
CREATE OR REPLACE FUNCTION public.user_set_status(
  p_status text, p_status_token_hash bytea, p_ctx public.ctx_proof
) RETURNS TABLE (o_outcome text, o_request_id uuid, o_requested_at timestamptz)
LANGUAGE plpgsql {DEFINER_HEADER} AS $$
DECLARE
  v_uid uuid;
  v_principal uuid;
  v_status text;
  v_n integer;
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
  -- Unlocked read (lock order 2.6): a fast refusal only; the guarded UPDATE below decides.
  SELECT u.status, u.audit_principal_id INTO v_status, v_principal
    FROM public.users u WHERE u.id = v_uid;
  IF v_status IS DISTINCT FROM 'active' THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::timestamptz;
    RETURN;
  END IF;
  BEGIN
    -- Lock order (2.6): inserting the request is exempt; then sessions, then users.
    -- A concurrent second request waits on the open-request unique index and then conflicts;
    -- DO NOTHING (no conflict target: identity_owner cannot read the arbiter column) turns it
    -- into 'invalid' (409) instead of a unique violation (500).
    INSERT INTO public.deletion_requests (id, user_audit_principal, requested_at, status,
                                          status_token_hash)
    VALUES (v_id, v_principal, v_now, 'queued', p_status_token_hash)
    ON CONFLICT DO NOTHING;
    IF NOT FOUND THEN
      RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::timestamptz;
      RETURN;
    END IF;
    -- 2.6: several session rows are locked in id order (review L1), so a concurrent suspension
    -- (same order) cannot interleave with a scan-order revocation and deadlock.
    PERFORM 1 FROM public.sessions s
     WHERE s.user_id = v_uid AND s.revoked_at IS NULL ORDER BY s.id FOR UPDATE;
    UPDATE public.sessions s SET revoked_at = v_now
     WHERE s.user_id = v_uid AND s.revoked_at IS NULL;
    UPDATE public.users u SET status = 'deletion_requested', deletion_requested_at = v_now,
           updated_at = v_now
     WHERE u.id = v_uid AND u.status = 'active';
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> 1 THEN
      -- RG5: the status changed after the unlocked read (e.g. an owner-CLI suspension that
      -- committed while this transaction waited on the sessions rows): undo the insert and
      -- the revocation, report a conflict.
      RAISE EXCEPTION 'user_set_status: status changed' USING ERRCODE = '{RACE_SQLSTATE}';
    END IF;
  EXCEPTION WHEN SQLSTATE '{RACE_SQLSTATE}' THEN
    RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::timestamptz;
    RETURN;
  END;
  PERFORM public.audit_append_identity(v_uid, 'privacy.deletion_requested', 'success',
    'deletion_request', v_id, NULL,
    pg_catalog.jsonb_build_object('deletion_request_id', v_id::text));
  RETURN QUERY SELECT 'ok'::text, v_id, v_now;
END
$$
"""  # noqa: S608 - reviewed constants only


# RG5 review L1: the owner-CLI suspension in lock order 2.6 (sessions before users).
_SET_SUSPENDED = rf"""
CREATE OR REPLACE FUNCTION public.cli_user_set_suspended(
  p_email_normalized text, p_suspend boolean
) RETURNS TABLE (o_outcome text, o_user_id uuid, o_from_status text, o_revoked integer)
LANGUAGE plpgsql {DEFINER_HEADER} AS $$
DECLARE
  v_uid uuid;
  v_status text;
  v_n integer := 0;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  -- 1. Resolve without a lock (2.6 step 1).
  SELECT u.id INTO v_uid FROM public.users u WHERE u.email_normalized = p_email_normalized;
  IF v_uid IS NULL OR p_suspend IS NULL THEN
    RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text, 0;
    RETURN;
  END IF;
  -- 2. sessions before users (2.6 step 4), several rows in id order.
  IF p_suspend THEN
    PERFORM 1 FROM public.sessions s
     WHERE s.user_id = v_uid AND s.revoked_at IS NULL ORDER BY s.id FOR UPDATE;
  END IF;
  -- 3. Lock and re-verify the user (2.6 step 3).
  SELECT u.status INTO v_status FROM public.users u WHERE u.id = v_uid FOR NO KEY UPDATE;
  IF v_status IS NULL THEN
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
"""  # noqa: S608 - reviewed constants only


def _as_replace(create_sql: str, language: str) -> str:
    """A frozen ``CREATE FUNCTION`` body as ``CREATE OR REPLACE`` with the 2.4 header restated
    (a replace would otherwise reset SECURITY DEFINER and the pinned search_path)."""
    marker = f"LANGUAGE {language} AS $$"
    if create_sql.count("CREATE FUNCTION") != 1 or create_sql.count(marker) != 1:
        raise RuntimeError("unexpected frozen function text")
    return create_sql.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION").replace(
        marker, f"LANGUAGE {language} {DEFINER_HEADER} AS $$"
    )


# --- 3. rate-limit scope -------------------------------------------------------------------------

NEW_SCOPE = "priv_deletion_status_global"
OLD_SCOPES: tuple[str, ...] = tuple(_identity.RATE_LIMIT_SCOPES)
SCOPES: tuple[str, ...] = (*OLD_SCOPES, NEW_SCOPE)


def _rate_limit_hit(scopes: Sequence[str]) -> str:
    frozen = str(_identity.RATE_LIMIT_HIT[1])
    old_list = _identity._in(OLD_SCOPES)
    if frozen.count(old_list) != 1:
        raise RuntimeError("unexpected frozen rate_limit_hit text")
    return _as_replace(frozen.replace(old_list, _identity._in(scopes)), "plpgsql")


def _scope_check(scopes: Sequence[str]) -> str:
    return (
        "ALTER TABLE public.rate_limit_buckets DROP CONSTRAINT ck_rate_limit_buckets_scope, "
        "ADD CONSTRAINT ck_rate_limit_buckets_scope CHECK (scope IN "
        f"{_identity._in(scopes)})"
    )


# --- 4. invites scrubbed with the user -----------------------------------------------------------

_SCRUB_INVITES = r"""
CREATE FUNCTION public.users_scrub_invites() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  DELETE FROM public.registration_invites i WHERE i.email_normalized = OLD.email_normalized;
  RETURN OLD;
END
$$
"""
_PURGE_INVITE_PRIVILEGES = ("SELECT (email_normalized)", "DELETE")


def upgrade() -> None:
    # 1. reads for the owner CLI
    grant_owner_role("source_runs", "admin_owner", [f"SELECT ({_RUN_COLUMNS})"])
    grant_owner_role("background_jobs", "admin_owner", [f"SELECT ({_QUEUE_COLUMNS})"])
    for signature, sql in READ_DEFINERS:
        op.execute(sql)
        harden_definer_function(signature, "admin_owner", ["app_migrator"])
    # 2. user_set_status (CREATE OR REPLACE keeps the owner and the EXECUTE grant)
    as_owner("identity_owner", [_USER_SET_STATUS, _SET_SUSPENDED])
    # 3. the deletion-status global ceiling
    op.execute(_scope_check(SCOPES))
    as_owner("limiter_owner", [_rate_limit_hit(SCOPES)])
    # 4. invites leave with the user
    grant_owner_role("registration_invites", "purge_owner", list(_PURGE_INVITE_PRIVILEGES))
    op.execute(_SCRUB_INVITES)
    harden_invoker_function("public.users_scrub_invites()")
    create_trigger("users_scrub_invites", "users", "AFTER DELETE", "public.users_scrub_invites")


def downgrade() -> None:
    op.execute("DROP TRIGGER users_scrub_invites ON public.users")
    op.execute("DROP FUNCTION public.users_scrub_invites()")
    op.execute(
        "REVOKE SELECT (email_normalized) ON TABLE public.registration_invites FROM purge_owner"
    )
    op.execute("REVOKE DELETE ON TABLE public.registration_invites FROM purge_owner")
    as_owner("limiter_owner", [_rate_limit_hit(OLD_SCOPES)])
    op.execute(f"DELETE FROM public.rate_limit_buckets WHERE scope = '{NEW_SCOPE}'")  # noqa: S608
    op.execute(_scope_check(OLD_SCOPES))
    as_owner(
        "identity_owner",
        [
            _as_replace(_privacy._USER_SET_STATUS, "plpgsql"),
            _as_replace(_admin_ops._SET_SUSPENDED, "plpgsql"),
        ],
    )
    for signature, _sql in reversed(READ_DEFINERS):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute(
        f"REVOKE SELECT ({_QUEUE_COLUMNS}) ON TABLE public.background_jobs FROM admin_owner"  # noqa: S608
    )
    op.execute(f"REVOKE SELECT ({_RUN_COLUMNS}) ON TABLE public.source_runs FROM admin_owner")  # noqa: S608
