"""Audit chain, background queue, auth-failure log (P1-T07).

Revision ID: 0002_audit_queue
Revises: 0001_baseline
Create Date: 2026-10-11

DATABASE_SCHEMA 2.1 (grants), 2.4 (definer template and list), 2.6 (audit head last),
6.1 (``background_jobs``, worker guard, defaults, ``retention_purge``), 6.2 (audit tables,
``audit_append``, one wrapper per owner role over the ungranted core, ``auth_failure_events``).

Scope notes (tables owned by later tasks do not exist yet):
- ``audit_principals.user_id`` gets its FK to ``users`` and the ``users`` AFTER INSERT trigger
  in P1-T09; ``audit_append`` resolves the scope through ``audit_principals.user_id`` (the
  same value as ``users.audit_principal_id``), so it does not need ``users``.
- ``audit_append`` accepts no ``admin.*`` read events yet: that rule needs ``users.role``
  (P1-T09/T22 replace the function).
- ``retention_purge`` returns a ``source_runs`` count of 0 until P1-T15 creates the table and
  replaces the body (the signature and result shape stay).

Every function body follows the 2.4 template: ``search_path = pg_catalog, pg_temp`` (set by
the helpers), every name outside pg_catalog schema-qualified, built-ins written
``pg_catalog.x`` so the prosrc lint (SEC-DB-08) can prove it, no dynamic SQL.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from migrations.helpers import (
    block_truncate,
    create_trigger,
    enable_user_rls,
    grant_app_roles,
    grant_owner_role,
    harden_definer_function,
    harden_internal_definer_function,
    harden_invoker_function,
    owner_policy,
)

revision: str = "0002_audit_queue"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "background_jobs",
    "audit_principals",
    "audit_chain_heads",
    "audit_events",
    "auth_failure_events",
)

_UUID_RE = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_SCOPE_CHECK = f"scope ~ '^(system|u:{_UUID_RE})$'"

# Audit ``details`` keys (6.2: ids, hash prefixes, counts, codes; mirrored in app.audit.chain).
DETAIL_KEYS = (
    "application_id",
    "approval_id",
    "attempts",
    "count",
    "deletion_request_id",
    "error_code",
    "from_status",
    "hash_prefix",
    "job_id",
    "job_type",
    "ok",
    "report_id",
    "request_id",
    "session_id",
    "source_id",
    "template",
    "to_status",
    "version_id",
)
_DETAIL_KEYS_SQL = "ARRAY[" + ", ".join(f"'{k}'" for k in DETAIL_KEYS) + "]::text[]"

API_ACTIONS = (
    "auth.login_succeeded",
    "auth.reauth_succeeded",
    "privacy.export",
    "job.report_created",
)
WORKER_ACTIONS = ("worker.email_sent", "worker.job_dead")
GATE_ACTIONS = ("application.applied_confirmed", "application.transitioned")
IDENTITY_ACTIONS = (
    "auth.registered",
    "auth.email_verified",
    "auth.password_reset",
    "auth.password_changed",
    "auth.session_created",
    "auth.logout",
    "auth.session_revoked",
    "auth.sessions_revoked_all",
    "auth.reauth_set",
    "privacy.deletion_requested",
)


def _in(values: Sequence[str]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


AUDIT_ARGS = "p_action text, p_outcome text, p_subject_type text, p_subject_id uuid, " + (
    "p_reason_code text, p_details jsonb"
)
AUDIT_TYPES = "text, text, text, uuid, text, jsonb"
CORE_SIG = "public.audit_chain_append(text, text, uuid, text, text, text, uuid, text, jsonb)"


def _create_tables() -> None:
    op.execute(
        """
        CREATE TABLE public.background_jobs (
          id uuid NOT NULL,
          type text NOT NULL,
          payload jsonb NOT NULL,
          sealed_secret bytea NULL,
          dedupe_key text NULL,
          status text NOT NULL DEFAULT 'queued',
          run_at timestamptz NOT NULL DEFAULT now(),
          attempts integer NOT NULL DEFAULT 0,
          max_attempts integer NOT NULL DEFAULT 5,
          locked_by text NULL,
          locked_until timestamptz NULL,
          claimed_at timestamptz NULL,
          last_error text NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz NULL,
          CONSTRAINT pk_background_jobs PRIMARY KEY (id),
          CONSTRAINT ck_background_jobs_type CHECK (type ~ '^[a-z][a-z0-9_]{0,62}$'),
          CONSTRAINT ck_background_jobs_payload CHECK (
            jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 4096),
          CONSTRAINT ck_background_jobs_status CHECK (
            status IN ('queued', 'running', 'succeeded', 'dead', 'cancelled')),
          CONSTRAINT ck_background_jobs_sealed_secret_live CHECK (
            status IN ('queued', 'running') OR sealed_secret IS NULL),
          CONSTRAINT ck_background_jobs_sealed_secret_size CHECK (
            sealed_secret IS NULL OR octet_length(sealed_secret) BETWEEN 2 AND 8192),
          CONSTRAINT ck_background_jobs_dedupe_key CHECK (
            dedupe_key IS NULL OR char_length(dedupe_key) BETWEEN 1 AND 200),
          CONSTRAINT ck_bg_jobs_max_attempts CHECK (
            max_attempts = CASE WHEN type = 'delete_account' THEN 30 ELSE 5 END),
          CONSTRAINT ck_background_jobs_attempts CHECK (attempts >= 0 AND attempts <= max_attempts),
          CONSTRAINT ck_background_jobs_locked_by CHECK (
            locked_by IS NULL OR char_length(locked_by) BETWEEN 1 AND 128),
          CONSTRAINT ck_background_jobs_last_error CHECK (
            last_error IS NULL
            OR last_error ~ '^[A-Za-z_][A-Za-z0-9_]{0,79}:[A-Z][A-Z0-9_]{0,63}$')
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE UNIQUE INDEX uq_jobs_dedupe ON public.background_jobs (dedupe_key) "
        "WHERE status IN ('queued', 'running')"
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE INDEX ix_bg_jobs_due ON public.background_jobs (run_at) "
        "WHERE status IN ('queued', 'running')"
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE INDEX ix_bg_jobs_finished ON public.background_jobs (finished_at) "
        "WHERE status IN ('succeeded', 'dead', 'cancelled')"
    )

    op.execute(
        """
        CREATE TABLE public.audit_principals (
          principal_id uuid NOT NULL,
          user_id uuid NOT NULL,
          CONSTRAINT pk_audit_principals PRIMARY KEY (principal_id),
          CONSTRAINT uq_audit_principals_user_id UNIQUE (user_id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE public.audit_chain_heads (
          scope text NOT NULL,
          last_seq bigint NOT NULL,
          last_hash bytea NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_audit_chain_heads PRIMARY KEY (scope),
          CONSTRAINT ck_audit_chain_heads_scope CHECK ({_SCOPE_CHECK}),
          CONSTRAINT ck_audit_chain_heads_last_seq CHECK (last_seq >= 0),
          CONSTRAINT ck_audit_chain_heads_last_hash CHECK (octet_length(last_hash) = 32)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE public.audit_events (
          id uuid NOT NULL,
          scope text NOT NULL,
          seq bigint NOT NULL,
          occurred_at timestamptz NOT NULL,
          actor_type text NOT NULL,
          actor_ref uuid NULL,
          action text NOT NULL,
          subject_type text NULL,
          subject_id uuid NULL,
          outcome text NOT NULL,
          reason_code text NULL,
          details jsonb NOT NULL DEFAULT '{{}}'::jsonb,
          prev_hash bytea NOT NULL,
          event_hash bytea NOT NULL,
          CONSTRAINT pk_audit_events PRIMARY KEY (id),
          CONSTRAINT uq_audit_events_scope_seq UNIQUE (scope, seq),
          CONSTRAINT ck_audit_events_scope CHECK ({_SCOPE_CHECK}),
          CONSTRAINT ck_audit_events_seq CHECK (seq >= 1),
          CONSTRAINT ck_audit_events_actor_type CHECK (
            actor_type IN ('user', 'admin', 'system', 'worker')),
          CONSTRAINT ck_audit_events_action CHECK (
            action ~ '^[a-z][a-z0-9_]{{0,31}}(\\.[a-z][a-z0-9_]{{0,47}}){{1,2}}$'),
          CONSTRAINT ck_audit_events_subject_type CHECK (
            subject_type IS NULL OR subject_type ~ '^[a-z][a-z0-9_]{{0,39}}$'),
          CONSTRAINT ck_audit_events_outcome CHECK (outcome IN ('success', 'denied', 'error')),
          CONSTRAINT ck_audit_events_reason_code CHECK (
            reason_code IS NULL OR reason_code ~ '^[a-z][a-z0-9_]{{0,63}}$'),
          CONSTRAINT ck_audit_events_details CHECK (jsonb_typeof(details) = 'object'),
          CONSTRAINT ck_audit_events_prev_hash CHECK (octet_length(prev_hash) = 32),
          CONSTRAINT ck_audit_events_event_hash CHECK (octet_length(event_hash) = 32)
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE UNIQUE INDEX uq_audit_one_consumed_per_approval ON public.audit_events "
        "(subject_id) WHERE action = 'approval.consumed'"
    )

    op.execute(
        """
        CREATE TABLE public.auth_failure_events (
          id uuid NOT NULL,
          occurred_at timestamptz NOT NULL DEFAULT now(),
          event text NOT NULL,
          key_hash bytea NOT NULL,
          request_id text NULL,
          CONSTRAINT pk_auth_failure_events PRIMARY KEY (id),
          CONSTRAINT ck_auth_failure_events_event CHECK (
            event IN ('login_failed', 'reauth_failed', 'rate_limited', 'invite_rejected')),
          CONSTRAINT ck_auth_failure_events_key_hash CHECK (octet_length(key_hash) = 32),
          CONSTRAINT ck_auth_failure_events_request_id CHECK (
            request_id IS NULL OR request_id ~ '^[A-Za-z0-9_-]{8,64}$')
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE INDEX ix_auth_failure_events_occurred_at ON public.auth_failure_events "
        "(occurred_at)"
    )


# --- background_jobs triggers (6.1) -----------------------------------------------------------

_DEFAULTS_FN = """
CREATE FUNCTION public.background_jobs_defaults() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  -- max_attempts comes from the job type, whatever the inserter wrote (D-009, SEC-DB-21).
  NEW.max_attempts := CASE WHEN NEW.type = 'delete_account' THEN 30 ELSE 5 END;
  RETURN NEW;
END
$$
"""

# Deny-by-default (M-3): every role except the allowlist is limited to claim, renewal, retry
# and finish. Constants: lease 15 min, renewal cap 2 h from claimed_at, backoff cap 1 h.
_GUARD_FN = """
CREATE FUNCTION public.background_jobs_worker_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_now timestamptz := pg_catalog.clock_timestamp();
  v_why text;
BEGIN
  IF current_user IN ('app_migrator', 'purge_owner', 'admin_owner') THEN
    IF TG_OP = 'DELETE' THEN
      RETURN OLD;
    END IF;
    RETURN NEW;
  END IF;

  IF TG_OP = 'DELETE' THEN
    v_why := 'delete';
  ELSIF NEW.id <> OLD.id OR NEW.type <> OLD.type OR NEW.payload <> OLD.payload
      OR NEW.dedupe_key IS DISTINCT FROM OLD.dedupe_key
      OR NEW.max_attempts <> OLD.max_attempts OR NEW.created_at <> OLD.created_at THEN
    v_why := 'immutable column';
  ELSIF OLD.status IN ('succeeded', 'dead', 'cancelled') THEN
    v_why := 'terminal row';
  ELSIF NEW.sealed_secret IS NOT NULL
      AND NEW.sealed_secret IS DISTINCT FROM OLD.sealed_secret THEN
    v_why := 'sealed_secret may only be cleared';
  ELSIF NEW.status = 'running'
      AND (OLD.status = 'queued' OR (OLD.status = 'running' AND OLD.locked_until < v_now)) THEN
    -- claim, or re-claim after the lease expired
    IF OLD.status = 'queued' AND OLD.run_at > v_now THEN
      v_why := 'claim before run_at';
    ELSIF OLD.attempts >= OLD.max_attempts THEN
      v_why := 'claim at max_attempts';
    ELSIF NEW.attempts <> OLD.attempts + 1 THEN
      v_why := 'claim must add one attempt';
    ELSIF NEW.locked_by IS NULL OR NEW.locked_until IS NULL
        OR NEW.locked_until > v_now + interval '15 minutes' THEN
      v_why := 'claim lease';
    ELSIF NEW.run_at <> OLD.run_at
        OR NEW.sealed_secret IS DISTINCT FROM OLD.sealed_secret
        OR NEW.finished_at IS DISTINCT FROM OLD.finished_at THEN
      v_why := 'claim changes';
    ELSE
      NEW.claimed_at := v_now;
      RETURN NEW;
    END IF;
  ELSIF NEW.claimed_at IS DISTINCT FROM OLD.claimed_at THEN
    v_why := 'claimed_at changes only in a claim';
  ELSIF OLD.status = 'running' AND NEW.status = 'running' THEN
    -- lease renewal (unexpired lease)
    IF OLD.claimed_at IS NULL OR v_now >= OLD.claimed_at + interval '2 hours' THEN
      v_why := 'renewal cap';
    ELSIF NEW.locked_until IS NULL
        OR NEW.locked_until > LEAST(v_now + interval '15 minutes',
                                    OLD.claimed_at + interval '2 hours') THEN
      v_why := 'renewal lease';
    ELSIF NEW.attempts <> OLD.attempts
        OR NEW.locked_by IS DISTINCT FROM OLD.locked_by
        OR NEW.run_at <> OLD.run_at
        OR NEW.last_error IS DISTINCT FROM OLD.last_error
        OR NEW.sealed_secret IS DISTINCT FROM OLD.sealed_secret
        OR NEW.finished_at IS DISTINCT FROM OLD.finished_at THEN
      v_why := 'renewal changes';
    ELSE
      RETURN NEW;
    END IF;
  ELSIF OLD.status = 'running' AND NEW.status = 'queued' THEN
    -- retry
    IF OLD.attempts >= OLD.max_attempts THEN
      v_why := 'retry at max_attempts';
    ELSIF NEW.attempts <> OLD.attempts THEN
      v_why := 'retry attempts';
    ELSIF NEW.run_at < GREATEST(OLD.run_at, v_now) OR NEW.run_at > v_now + interval '1 hour' THEN
      v_why := 'retry run_at';
    ELSIF NEW.locked_by IS NOT NULL OR NEW.locked_until IS NOT NULL THEN
      v_why := 'retry lease';
    ELSIF NEW.sealed_secret IS DISTINCT FROM OLD.sealed_secret
        OR NEW.finished_at IS DISTINCT FROM OLD.finished_at THEN
      v_why := 'retry changes';
    ELSE
      RETURN NEW;
    END IF;
  ELSIF OLD.status = 'running' AND NEW.status IN ('succeeded', 'dead') THEN
    -- finish
    IF NEW.finished_at IS NULL OR NEW.sealed_secret IS NOT NULL THEN
      v_why := 'finish needs finished_at and no secret';
    ELSIF NEW.attempts <> OLD.attempts OR NEW.run_at <> OLD.run_at THEN
      v_why := 'finish changes';
    ELSE
      RETURN NEW;
    END IF;
  ELSE
    v_why := 'transition';
  END IF;

  RAISE EXCEPTION 'background_jobs_worker_guard: % refused (%)', TG_OP, v_why
    USING ERRCODE = 'insufficient_privilege';
END
$$
"""

# --- retention_purge (6.1, M-3) -----------------------------------------------------------------

_RETENTION_FN = """
CREATE FUNCTION public.retention_purge()
RETURNS TABLE (o_background_jobs integer, o_auth_failure_events integer, o_source_runs integer)
LANGUAGE plpgsql AS $$
BEGIN
  -- Fixed constants, no parameters: nothing younger than the retention is ever deleted.
  DELETE FROM public.background_jobs
   WHERE status IN ('succeeded', 'dead', 'cancelled')
     AND finished_at < pg_catalog.clock_timestamp() - interval '30 days';
  GET DIAGNOSTICS o_background_jobs = ROW_COUNT;
  DELETE FROM public.auth_failure_events
   WHERE occurred_at < pg_catalog.clock_timestamp() - interval '7 days';
  GET DIAGNOSTICS o_auth_failure_events = ROW_COUNT;
  -- source_runs (90 days) is added by P1-T15 when the table exists.
  o_source_runs := 0;
  RETURN NEXT;
END
$$
"""

# --- audit (6.2) --------------------------------------------------------------------------------

_AUDIT_IMMUTABLE_FN = """
CREATE FUNCTION public.audit_events_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit_events is append-only (% refused)', TG_OP
    USING ERRCODE = 'insufficient_privilege';
END
$$
"""

_HEADS_GUARD_FN = """
CREATE FUNCTION public.audit_chain_heads_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND NEW.scope = OLD.scope AND NEW.last_seq = OLD.last_seq + 1 THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'audit_chain_heads: % refused (heads only advance by one)', TG_OP
    USING ERRCODE = 'insufficient_privilege';
END
$$
"""

# Core: no EXECUTE grant; reachable only from the wrappers (all owned by audit_owner).
# Hash input (ADR 0006 item 7, domain prefix oos-audit-v1): "oos-audit-v1" || F(scope) ||
# F(seq) || F(occurred_at microseconds) || F(actor_type) || F(actor_ref) || F(action) ||
# F(subject_type) || F(subject_id) || F(outcome) || F(reason_code) || F(details), with
# F(x) = uint32_be(octet_length(b)) || b, b = UTF-8 text form, absent = empty string (same
# rule as the context proof, 2.5). details = for each key in bytewise order F(key) ||
# F(tag ':' value), tag s (string), i (integer), b (boolean).
# event_hash = SHA-256(prev_hash || message). Python mirror: app.audit.chain.
# S608: reviewed migration constants only; no runtime value reaches these strings.
_CORE_FN = f"""
CREATE FUNCTION public.audit_chain_append(
  p_scope text, p_actor_type text, p_actor_ref uuid, {AUDIT_ARGS}
) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE
  v_seq bigint;
  v_prev bytea;
  v_ts timestamptz := pg_catalog.clock_timestamp();
  v_id uuid := pg_catalog.gen_random_uuid();
  v_details bytea := ''::bytea;
  v_key text;
  v_val jsonb;
  v_txt text;
  v_kb bytea;
  v_vb bytea;
  v_n integer := 0;
  v_fields text[];
  v_f text;
  v_b bytea;
  v_msg bytea;
  v_hash bytea;
BEGIN
  IF p_details IS NULL OR pg_catalog.jsonb_typeof(p_details) <> 'object' THEN
    RAISE EXCEPTION 'audit: details must be an object' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  FOR v_key, v_val IN
    SELECT e.key, e.value FROM pg_catalog.jsonb_each(p_details) e ORDER BY e.key COLLATE "C"
  LOOP
    v_n := v_n + 1;
    IF v_n > 16 OR NOT (v_key = ANY ({_DETAIL_KEYS_SQL})) THEN
      RAISE EXCEPTION 'audit: details key not allowed' USING ERRCODE = 'invalid_parameter_value';
    END IF;
    CASE pg_catalog.jsonb_typeof(v_val)
      WHEN 'string' THEN
        v_txt := v_val #>> '{{}}';
        IF v_txt !~ '^[A-Za-z0-9_.:-]{{1,128}}$' THEN
          RAISE EXCEPTION 'audit: details value not allowed'
            USING ERRCODE = 'invalid_parameter_value';
        END IF;
        v_txt := 's:' || v_txt;
      WHEN 'number' THEN
        v_txt := v_val::text;
        IF v_txt !~ '^-?(0|[1-9][0-9]{{0,14}})$' THEN
          RAISE EXCEPTION 'audit: details value not allowed'
            USING ERRCODE = 'invalid_parameter_value';
        END IF;
        v_txt := 'i:' || v_txt;
      WHEN 'boolean' THEN
        v_txt := 'b:' || v_val::text;
      ELSE
        RAISE EXCEPTION 'audit: details value not allowed'
          USING ERRCODE = 'invalid_parameter_value';
    END CASE;
    v_kb := pg_catalog.convert_to(v_key, 'UTF8');
    v_vb := pg_catalog.convert_to(v_txt, 'UTF8');
    v_details := v_details || pg_catalog.int4send(pg_catalog.octet_length(v_kb)) || v_kb
                           || pg_catalog.int4send(pg_catalog.octet_length(v_vb)) || v_vb;
  END LOOP;

  -- Chain head: always the LAST lock of the transaction (2.6).
  INSERT INTO public.audit_chain_heads (scope, last_seq, last_hash, updated_at)
  VALUES (p_scope, 0, pg_catalog.decode(pg_catalog.repeat('00', 32), 'hex'), v_ts)
  ON CONFLICT (scope) DO NOTHING;
  SELECT h.last_seq, h.last_hash INTO v_seq, v_prev
    FROM public.audit_chain_heads h WHERE h.scope = p_scope FOR UPDATE;
  v_seq := v_seq + 1;

  v_fields := ARRAY[
    p_scope,
    v_seq::text,
    ((EXTRACT(EPOCH FROM v_ts) * 1000000)::bigint)::text,
    p_actor_type,
    COALESCE(p_actor_ref::text, ''),
    p_action,
    COALESCE(p_subject_type, ''),
    COALESCE(p_subject_id::text, ''),
    p_outcome,
    COALESCE(p_reason_code, '')
  ];
  v_msg := pg_catalog.convert_to('oos-audit-v1', 'UTF8');
  FOREACH v_f IN ARRAY v_fields LOOP
    v_b := pg_catalog.convert_to(v_f, 'UTF8');
    v_msg := v_msg || pg_catalog.int4send(pg_catalog.octet_length(v_b)) || v_b;
  END LOOP;
  v_msg := v_msg || pg_catalog.int4send(pg_catalog.octet_length(v_details)) || v_details;
  v_hash := pg_catalog.sha256(v_prev || v_msg);

  INSERT INTO public.audit_events (id, scope, seq, occurred_at, actor_type, actor_ref, action,
    subject_type, subject_id, outcome, reason_code, details, prev_hash, event_hash)
  VALUES (v_id, p_scope, v_seq, v_ts, p_actor_type, p_actor_ref, p_action, p_subject_type,
    p_subject_id, p_outcome, p_reason_code, p_details, v_prev, v_hash);
  UPDATE public.audit_chain_heads
     SET last_seq = v_seq, last_hash = v_hash, updated_at = v_ts
   WHERE scope = p_scope;
  RETURN v_id;
END
$$
"""  # noqa: S608 - reviewed constants only


def _refuse(name: str) -> str:
    return f"RAISE EXCEPTION '{name}: action not allowed' USING ERRCODE = 'insufficient_privilege';"


def _principal_lookup(name: str, user_expr: str) -> str:
    return f"""
  IF {user_expr} IS NULL THEN
    RAISE EXCEPTION '{name}: no user' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT p.principal_id INTO v_principal FROM public.audit_principals p
   WHERE p.user_id = {user_expr};
  IF NOT FOUND THEN
    RAISE EXCEPTION '{name}: no audit principal' USING ERRCODE = 'insufficient_privilege';
  END IF;"""  # noqa: S608 - reviewed constants only


_CALL_ARGS = "p_action, p_outcome, p_subject_type, p_subject_id, p_reason_code, p_details"

# audit_append (M-5): scope derived from app.user_id (raises when unset), per-caller allowlist
# keyed on the login role (session_user: app roles are members of no role and cannot SET ROLE).
_APPEND_FN = f"""
CREATE FUNCTION public.audit_append({AUDIT_ARGS}) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid := NULLIF(pg_catalog.current_setting('app.user_id', true), '')::uuid;
  v_caller text := session_user;
  v_actor text;
  v_principal uuid;
BEGIN
  IF v_caller = 'app_api' THEN
    IF NOT (p_action IN {_in(API_ACTIONS)} OR p_action LIKE 'profile.%') THEN
      {_refuse("audit_append")}
    END IF;
    v_actor := 'user';
  ELSIF v_caller = 'app_worker' THEN
    IF NOT (p_action IN {_in(WORKER_ACTIONS)}) THEN
      {_refuse("audit_append")}
    END IF;
    v_actor := 'worker';
  ELSE
    RAISE EXCEPTION 'audit_append: caller not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  {_principal_lookup("audit_append", "v_uid")}
  RETURN public.audit_chain_append('u:' || v_principal::text, v_actor,
    CASE WHEN v_actor = 'user' THEN v_principal END, {_CALL_ARGS});
END
$$
"""


def _user_wrapper(name: str, allowed: str, actor: str) -> str:
    return f"""
CREATE FUNCTION public.{name}(p_user uuid, {AUDIT_ARGS}) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE
  v_principal uuid;
BEGIN
  IF NOT ({allowed}) THEN
    {_refuse(name)}
  END IF;
  {_principal_lookup(name, "p_user")}
  RETURN public.audit_chain_append('u:' || v_principal::text, '{actor}', v_principal,
    {_CALL_ARGS});
END
$$
"""


def _system_wrapper(name: str, allowed: str, actor: str) -> str:
    return f"""
CREATE FUNCTION public.{name}({AUDIT_ARGS}) RETURNS uuid
LANGUAGE plpgsql AS $$
BEGIN
  IF NOT ({allowed}) THEN
    {_refuse(name)}
  END IF;
  RETURN public.audit_chain_append('system', '{actor}', NULL, {_CALL_ARGS});
END
$$
"""


WRAPPERS: tuple[tuple[str, str, str], ...] = (
    # (signature, sql, EXECUTE grantee)
    (
        f"public.audit_append_gate(uuid, {AUDIT_TYPES})",
        _user_wrapper(
            "audit_append_gate",
            f"p_action LIKE 'approval.%' OR p_action IN {_in(GATE_ACTIONS)}",
            "user",
        ),
        "gate_owner",
    ),
    (
        f"public.audit_append_identity(uuid, {AUDIT_TYPES})",
        _user_wrapper("audit_append_identity", f"p_action IN {_in(IDENTITY_ACTIONS)}", "user"),
        "identity_owner",
    ),
    (
        f"public.audit_append_admin(uuid, {AUDIT_TYPES})",
        _user_wrapper("audit_append_admin", "p_action LIKE 'admin.%'", "admin"),
        "admin_owner",
    ),
    (
        f"public.audit_append_purge({AUDIT_TYPES})",
        _system_wrapper("audit_append_purge", "p_action = 'privacy.user_deleted'", "system"),
        "purge_owner",
    ),
    (
        f"public.audit_append_cli({AUDIT_TYPES})",
        _system_wrapper(
            "audit_append_cli",
            "p_action LIKE 'admin.%' OR p_action = 'privacy.user_deleted'",
            "admin",
        ),
        "app_migrator",
    ),
)


def _grants() -> None:
    # Privilege matrix (2.1): app roles; then the owner-role table privileges (2.1 owner table).
    grant_app_roles(
        "background_jobs",
        api=["SELECT", "INSERT (id, type, payload, sealed_secret, dedupe_key, run_at)"],
        worker=[
            "SELECT",
            "UPDATE (status, run_at, attempts, locked_by, locked_until, last_error, "
            "sealed_secret, finished_at)",
        ],
    )
    grant_app_roles("audit_events", api=["SELECT"], worker=["SELECT"])
    grant_app_roles("audit_chain_heads", api=["SELECT"], worker=["SELECT"])
    grant_app_roles("audit_principals")
    # occurred_at is NOT in the column grant: the DB default stamps it, so a caller cannot
    # back- or future-date a row to dodge the 7-day retention.
    grant_app_roles(
        "auth_failure_events",
        api=["INSERT (id, event, key_hash, request_id)"],
        worker=["SELECT"],
    )

    grant_owner_role("audit_events", "audit_owner", ["INSERT", "SELECT"])
    grant_owner_role("audit_chain_heads", "audit_owner", ["INSERT", "SELECT", "UPDATE"])
    grant_owner_role("audit_principals", "audit_owner", ["INSERT", "SELECT"])
    grant_owner_role("audit_principals", "purge_owner", ["SELECT", "DELETE"])
    grant_owner_role(
        "background_jobs",
        "purge_owner",
        [
            "SELECT (id, type, status, payload, finished_at)",
            "UPDATE (status, sealed_secret, finished_at)",
            "DELETE",
        ],
    )
    grant_owner_role(
        "background_jobs",
        "admin_owner",
        [
            "SELECT (id, type, status, attempts, max_attempts)",
            "UPDATE (status, run_at, attempts, last_error)",
        ],
    )
    grant_owner_role("auth_failure_events", "purge_owner", ["SELECT (id, occurred_at)", "DELETE"])

    # audit_principals carries user_id: RLS forced (2.3), explicit owner policies (2.1).
    enable_user_rls("audit_principals")
    owner_policy("audit_principals", "audit_owner")
    owner_policy("audit_principals", "purge_owner")


def _triggers() -> None:
    op.execute(_DEFAULTS_FN)
    harden_invoker_function("public.background_jobs_defaults()")
    create_trigger(
        "background_jobs_defaults",
        "background_jobs",
        "BEFORE INSERT",
        "public.background_jobs_defaults",
    )
    op.execute(_GUARD_FN)
    harden_invoker_function("public.background_jobs_worker_guard()")
    create_trigger(
        "background_jobs_worker_guard",
        "background_jobs",
        "BEFORE UPDATE OR DELETE",
        "public.background_jobs_worker_guard",
    )
    op.execute(_AUDIT_IMMUTABLE_FN)
    harden_invoker_function("public.audit_events_immutable()")
    create_trigger(
        "audit_events_immutable",
        "audit_events",
        "BEFORE UPDATE OR DELETE",
        "public.audit_events_immutable",
    )
    op.execute(_HEADS_GUARD_FN)
    harden_invoker_function("public.audit_chain_heads_guard()")
    create_trigger(
        "audit_chain_heads_guard",
        "audit_chain_heads",
        "BEFORE UPDATE OR DELETE",
        "public.audit_chain_heads_guard",
    )
    for table in TABLES:
        block_truncate(table)


def _functions() -> None:
    op.execute(_RETENTION_FN)
    harden_definer_function("public.retention_purge()", "purge_owner", ["app_worker"])
    op.execute(_CORE_FN)
    harden_internal_definer_function(CORE_SIG, "audit_owner")
    op.execute(_APPEND_FN)
    harden_definer_function(
        f"public.audit_append({AUDIT_TYPES})", "audit_owner", ["app_api", "app_worker"]
    )
    for signature, sql, grantee in WRAPPERS:
        op.execute(sql)
        harden_definer_function(signature, "audit_owner", [grantee])


def upgrade() -> None:
    _create_tables()
    _grants()
    _triggers()
    _functions()


def downgrade() -> None:
    # Functions owned by owner roles: app_migrator can drop them (it owns schema public).
    for signature, _sql, _grantee in reversed(WRAPPERS):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute(f"DROP FUNCTION public.audit_append({AUDIT_TYPES})")
    op.execute(f"DROP FUNCTION {CORE_SIG}")
    op.execute("DROP FUNCTION public.retention_purge()")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE public.{table}")
    for fn in (
        "audit_chain_heads_guard",
        "audit_events_immutable",
        "background_jobs_worker_guard",
        "background_jobs_defaults",
    ):
        op.execute(f"DROP FUNCTION public.{fn}()")
