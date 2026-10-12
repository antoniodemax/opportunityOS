"""Identity: users, sessions, tokens, policies, invites, settings, gate keys, rate limits.

Revision ID: 0003_identity
Revises: 0002_audit_queue
Create Date: 2026-10-12

P1-T09/P1-T10. DATABASE_SCHEMA 2.1 (grants, owner roles), 2.3 (RLS), 2.4 (definer template
and list), 2.5 (context proof ``ctx_proof``/``ctx_message``/``ctx_verify``), 3.1-3.7 (identity
tables and definers), 6.4 (``system_settings``, ``gate_keys``).

Also completes two P1-T07 deferrals: ``audit_principals.user_id`` gets its FK to ``users`` and
the ``users`` AFTER INSERT trigger ``users_create_principal`` (owner ``audit_owner``) creates the
principal row.

Not here (later tasks): ``user_set_status``/``deletion_requests`` (P1-T21),
``deletion_status_lookup`` (P1-T21), admin definers (P1-T22/Phase 5).

Every function body follows the 2.4 template (search_path pinned by the helpers, every name
outside pg_catalog schema-qualified, built-ins written ``pg_catalog.x``, no dynamic SQL) and
the 2.4 rule 4 ownership predicate. Business denials are returned as outcomes, never raised.
Session timeouts (idle 30 min sliding at most once a minute, absolute 8 h) are fixed here
(DATABASE_SCHEMA 3.2; changing them is a migration).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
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

revision: str = "0003_identity"
down_revision: str | None = "0002_audit_queue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "users",
    "sessions",
    "one_time_tokens",
    "policy_documents",
    "policy_acceptances",
    "registration_invites",
    "system_settings",
    "gate_keys",
    "rate_limit_buckets",
)

# DATABASE_SCHEMA 3.5 fixed scope list (Phase 1). Mirrored in app.platform.ratelimit.SCOPES.
RATE_LIMIT_SCOPES = (
    "auth_login_email",
    "auth_login_ip",
    "auth_register_email",
    "auth_register_ip",
    "auth_resend_email",
    "auth_resend_ip",
    "auth_forgot_email",
    "auth_forgot_ip",
    "auth_verify_reset_ip",
    "auth_verify_reset_global",
    "auth_login_global",
    "priv_deletion_status_ip",
    "read",
    "write",
    "search",
    "export",
    "admin",
)

# Policy documents v1 (drafts, B-09). The content hash is of the shipped file bytes.
POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
POLICY_DOCS = (
    ("8a3f0c4e-1d2b-4c5a-9e6f-000000000001", "terms", "1", "terms-v1.md"),
    ("8a3f0c4e-1d2b-4c5a-9e6f-000000000002", "privacy", "1", "privacy-v1.md"),
)

USER_API_COLUMNS = (
    "id, email, email_normalized, role, email_verified_at, status, deletion_requested_at, "
    "profile_revision, audit_principal_id, created_at, updated_at"
)
SESSION_API_COLUMNS = (
    "id, user_id, created_at, last_seen_at, idle_expires_at, absolute_expires_at, reauth_at, "
    "user_agent_summary, revoked_at"
)
TOKEN_API_COLUMNS = "id, user_id, purpose, expires_at, consumed_at, created_at"

CTX = "public.ctx_proof"


def _in(values: Sequence[str]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


def _create_tables() -> None:
    op.execute("CREATE TYPE public.ctx_proof AS (key_id smallint, exp timestamptz, mac bytea)")
    op.execute(
        """
        CREATE TABLE public.users (
          id uuid NOT NULL,
          email text NOT NULL,
          email_normalized text NOT NULL,
          password_hash text NOT NULL,
          role text NOT NULL DEFAULT 'user',
          email_verified_at timestamptz NULL,
          status text NOT NULL DEFAULT 'active',
          deletion_requested_at timestamptz NULL,
          profile_revision integer NOT NULL DEFAULT 0,
          audit_principal_id uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_users PRIMARY KEY (id),
          CONSTRAINT uq_users_email_normalized UNIQUE (email_normalized),
          CONSTRAINT uq_users_audit_principal_id UNIQUE (audit_principal_id),
          CONSTRAINT ck_users_role CHECK (role IN ('user', 'admin')),
          CONSTRAINT ck_users_status CHECK (
            status IN ('active', 'suspended', 'deletion_requested')),
          CONSTRAINT ck_users_email CHECK (char_length(email) BETWEEN 3 AND 254),
          CONSTRAINT ck_users_email_normalized CHECK (
            char_length(email_normalized) BETWEEN 3 AND 254
            AND email_normalized = lower(btrim(email_normalized))),
          CONSTRAINT ck_users_password_hash CHECK (password_hash LIKE '$argon2id$%'),
          CONSTRAINT ck_users_profile_revision CHECK (profile_revision >= 0)
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute("CREATE INDEX ix_users_status ON public.users (status) WHERE status <> 'active'")
    op.execute(
        "ALTER TABLE public.audit_principals ADD CONSTRAINT fk_audit_principals_user_id_users "
        "FOREIGN KEY (user_id) REFERENCES public.users (id) ON DELETE CASCADE"
    )
    op.execute(
        """
        CREATE TABLE public.sessions (
          id uuid NOT NULL,
          user_id uuid NOT NULL,
          token_hash bytea NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          last_seen_at timestamptz NOT NULL DEFAULT now(),
          idle_expires_at timestamptz NOT NULL,
          absolute_expires_at timestamptz NOT NULL,
          reauth_at timestamptz NULL,
          user_agent_summary text NULL,
          revoked_at timestamptz NULL,
          CONSTRAINT pk_sessions PRIMARY KEY (id),
          CONSTRAINT fk_sessions_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT uq_sessions_token_hash UNIQUE (token_hash),
          CONSTRAINT ck_sessions_token_hash CHECK (octet_length(token_hash) = 32),
          CONSTRAINT ck_sessions_absolute CHECK (absolute_expires_at >= created_at),
          CONSTRAINT ck_sessions_user_agent_summary CHECK (
            user_agent_summary IS NULL OR user_agent_summary ~ '^[a-z]{1,16}$')
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute("CREATE INDEX ix_sessions_user_id ON public.sessions (user_id)")
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute("CREATE INDEX ix_sessions_expiry ON public.sessions (absolute_expires_at)")
    op.execute(
        """
        CREATE TABLE public.one_time_tokens (
          id uuid NOT NULL,
          user_id uuid NOT NULL,
          purpose text NOT NULL,
          token_hash bytea NOT NULL,
          expires_at timestamptz NOT NULL,
          consumed_at timestamptz NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_one_time_tokens PRIMARY KEY (id),
          CONSTRAINT fk_one_time_tokens_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT uq_one_time_tokens_token_hash UNIQUE (token_hash),
          CONSTRAINT ck_one_time_tokens_purpose CHECK (
            purpose IN ('verify_email', 'reset_password')),
          CONSTRAINT ck_one_time_tokens_token_hash CHECK (octet_length(token_hash) = 32),
          CONSTRAINT ck_one_time_tokens_expiry CHECK (
            expires_at <= created_at + interval '24 hours')
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE INDEX ix_one_time_tokens_user_purpose ON public.one_time_tokens "
        "(user_id, purpose, created_at)"
    )
    op.execute(
        """
        CREATE TABLE public.policy_documents (
          id uuid NOT NULL,
          kind text NOT NULL,
          version text NOT NULL,
          content_sha256 bytea NOT NULL,
          effective_at timestamptz NOT NULL,
          is_current boolean NOT NULL DEFAULT false,
          CONSTRAINT pk_policy_documents PRIMARY KEY (id),
          CONSTRAINT uq_policy_documents_kind_version UNIQUE (kind, version),
          CONSTRAINT ck_policy_documents_kind CHECK (kind IN ('terms', 'privacy')),
          CONSTRAINT ck_policy_documents_version CHECK (version ~ '^[0-9A-Za-z.-]{1,32}$'),
          CONSTRAINT ck_policy_documents_sha CHECK (octet_length(content_sha256) = 32)
        )
        """
    )
    # migration-lint: allow index-not-concurrent -- table created empty in this revision
    op.execute(
        "CREATE UNIQUE INDEX uq_policy_current ON public.policy_documents (kind) WHERE is_current"
    )
    op.execute(
        """
        CREATE TABLE public.policy_acceptances (
          id uuid NOT NULL,
          user_id uuid NOT NULL,
          policy_document_id uuid NOT NULL,
          accepted_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_policy_acceptances PRIMARY KEY (id),
          CONSTRAINT fk_policy_acceptances_user_id_users FOREIGN KEY (user_id)
            REFERENCES public.users (id) ON DELETE CASCADE,
          CONSTRAINT fk_policy_acceptances_policy_document_id_policy_documents
            FOREIGN KEY (policy_document_id) REFERENCES public.policy_documents (id),
          CONSTRAINT uq_policy_acceptances_user_id_policy_document_id
            UNIQUE (user_id, policy_document_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.registration_invites (
          id uuid NOT NULL,
          code_hash bytea NOT NULL,
          email_normalized text NULL,
          created_by_principal uuid NOT NULL,
          expires_at timestamptz NOT NULL,
          consumed_at timestamptz NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_registration_invites PRIMARY KEY (id),
          CONSTRAINT uq_registration_invites_code_hash UNIQUE (code_hash),
          CONSTRAINT ck_registration_invites_code_hash CHECK (octet_length(code_hash) = 32),
          CONSTRAINT ck_registration_invites_expiry CHECK (
            expires_at <= created_at + interval '30 days'),
          CONSTRAINT ck_registration_invites_email CHECK (
            email_normalized IS NULL OR email_normalized = lower(btrim(email_normalized)))
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.system_settings (
          id boolean NOT NULL DEFAULT true,
          registration_mode text NOT NULL DEFAULT 'invite_only',
          deletion_grace_minutes integer NOT NULL DEFAULT 60,
          deletion_max_per_hour integer NOT NULL DEFAULT 20,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_system_settings PRIMARY KEY (id),
          CONSTRAINT ck_system_settings_single_row CHECK (id),
          CONSTRAINT ck_system_settings_registration_mode CHECK (
            registration_mode IN ('closed', 'invite_only', 'open')),
          CONSTRAINT ck_system_settings_grace CHECK (
            deletion_grace_minutes BETWEEN 60 AND 43200),
          CONSTRAINT ck_system_settings_max_per_hour CHECK (deletion_max_per_hour > 0)
        )
        """
    )
    op.execute(
        "INSERT INTO public.system_settings (id, registration_mode) VALUES (true, 'invite_only')"
    )
    op.execute(
        """
        CREATE TABLE public.gate_keys (
          key_id smallint NOT NULL,
          key bytea NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          retired_at timestamptz NULL,
          CONSTRAINT pk_gate_keys PRIMARY KEY (key_id),
          CONSTRAINT ck_gate_keys_key CHECK (octet_length(key) = 32),
          CONSTRAINT ck_gate_keys_key_id CHECK (key_id > 0)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE public.rate_limit_buckets (
          scope text NOT NULL,
          key_hash bytea NOT NULL,
          window_start timestamptz NOT NULL,
          count integer NOT NULL DEFAULT 1,
          CONSTRAINT pk_rate_limit_buckets PRIMARY KEY (scope, key_hash, window_start),
          CONSTRAINT ck_rate_limit_buckets_scope CHECK (scope IN {_in(RATE_LIMIT_SCOPES)}),
          CONSTRAINT ck_rate_limit_buckets_key_hash CHECK (octet_length(key_hash) = 32),
          CONSTRAINT ck_rate_limit_buckets_count CHECK (count >= 1)
        )
        """
    )


def _seed_policies() -> None:
    stmt = sa.text(
        "INSERT INTO public.policy_documents (id, kind, version, content_sha256, effective_at, "
        "is_current) VALUES (CAST(:id AS uuid), :kind, :version, :sha, "
        "TIMESTAMPTZ '2026-10-12 00:00:00+00', true)"
    )
    for doc_id, kind, version, filename in POLICY_DOCS:
        digest = hashlib.sha256((POLICY_DIR / filename).read_bytes()).digest()
        op.get_bind().execute(stmt, {"id": doc_id, "kind": kind, "version": version, "sha": digest})


def _grants() -> None:
    grant_app_roles(
        "users",
        api=[f"SELECT ({USER_API_COLUMNS})", "UPDATE (profile_revision, updated_at)"],
        worker=["SELECT (id, email, email_normalized, status, audit_principal_id)"],
    )
    grant_app_roles("sessions", api=[f"SELECT ({SESSION_API_COLUMNS})"])
    grant_app_roles("one_time_tokens", api=[f"SELECT ({TOKEN_API_COLUMNS})"])
    grant_app_roles("policy_documents", api=["SELECT"])
    grant_app_roles("policy_acceptances", api=["SELECT", "INSERT"])
    grant_app_roles("registration_invites")
    grant_app_roles("system_settings", api=["SELECT"], worker=["SELECT"])
    grant_app_roles("gate_keys")
    grant_app_roles("rate_limit_buckets")

    # Owner roles (2.1 owner table).
    grant_owner_role(
        "sessions",
        "gate_owner",
        ["SELECT (id, user_id, revoked_at, idle_expires_at, absolute_expires_at, reauth_at)"],
    )
    grant_owner_role("users", "gate_owner", ["SELECT (id, status, role)"])
    grant_owner_role("gate_keys", "gate_owner", ["SELECT"])
    for table in ("users", "sessions", "one_time_tokens", "registration_invites"):
        grant_owner_role(table, "identity_owner", ["SELECT", "INSERT", "UPDATE"])
    for table in ("sessions", "one_time_tokens", "registration_invites"):
        grant_owner_role(table, "identity_owner", ["DELETE"])
    grant_owner_role("policy_acceptances", "identity_owner", ["INSERT"])
    grant_owner_role("policy_documents", "identity_owner", ["SELECT"])
    grant_owner_role("system_settings", "identity_owner", ["SELECT"])
    grant_owner_role("users", "audit_owner", ["SELECT (id, role)"])
    for table in ("users", "sessions", "one_time_tokens", "policy_acceptances"):
        grant_owner_role(table, "purge_owner", ["SELECT", "DELETE"])
    grant_owner_role("system_settings", "purge_owner", ["SELECT"])
    grant_owner_role("users", "admin_owner", ["SELECT (id, role, status)"])
    grant_owner_role(
        "rate_limit_buckets", "limiter_owner", ["SELECT", "INSERT", "UPDATE", "DELETE"]
    )

    # RLS (2.3): users keyed on id; C tables on user_id; explicit owner-role policies (2.1).
    enable_user_rls("users", column="id")
    for table in ("sessions", "one_time_tokens", "policy_acceptances"):
        enable_user_rls(table)
    for owner in ("gate_owner", "identity_owner", "audit_owner", "purge_owner", "admin_owner"):
        owner_policy("users", owner)
    for owner in ("gate_owner", "identity_owner", "purge_owner"):
        owner_policy("sessions", owner)
    for owner in ("identity_owner", "purge_owner"):
        owner_policy("one_time_tokens", owner)
        owner_policy("policy_acceptances", owner)


# --- Triggers on users (3.1, 6.2) ---------------------------------------------------------------

_USERS_GUARD_FN = r"""
CREATE FUNCTION public.users_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF current_user NOT IN ('identity_owner', 'app_migrator') THEN
      RAISE EXCEPTION 'users_guard: insert not permitted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF current_user = 'identity_owner' AND (NEW.role <> 'user'
        OR NEW.email_verified_at IS NOT NULL OR NEW.status <> 'active') THEN
      RAISE EXCEPTION 'users_guard: invalid new user' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
  END IF;
  IF (NEW.role, NEW.email_verified_at, NEW.status, NEW.password_hash, NEW.email,
      NEW.email_normalized, NEW.audit_principal_id, NEW.id)
     IS DISTINCT FROM (OLD.role, OLD.email_verified_at, OLD.status, OLD.password_hash,
      OLD.email, OLD.email_normalized, OLD.audit_principal_id, OLD.id)
     AND current_user NOT IN ('identity_owner', 'app_migrator', 'purge_owner') THEN
    RAISE EXCEPTION 'users_guard: protected column' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.role IS DISTINCT FROM OLD.role AND current_user <> 'app_migrator' THEN
    RAISE EXCEPTION 'users_guard: role change' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$
"""

_CREATE_PRINCIPAL_FN = r"""
CREATE FUNCTION public.users_create_principal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO public.audit_principals (principal_id, user_id)
  VALUES (NEW.audit_principal_id, NEW.id);
  RETURN NULL;
END
$$
"""

# --- Context proof (2.5) ----------------------------------------------------------------------

CTX_MESSAGE_SIG = "public.ctx_message(smallint, text, text, text, timestamptz, text[], timestamptz)"
_CTX_MESSAGE_FN = r"""
CREATE FUNCTION public.ctx_message(
  p_key_id smallint, p_op text, p_user text, p_session text, p_reauth_at timestamptz,
  p_subject text[], p_exp timestamptz
) RETURNS bytea LANGUAGE plpgsql STABLE AS $$
DECLARE
  v_msg bytea := pg_catalog.convert_to('oos-ctx-v1', 'UTF8');
  v_subject bytea := pg_catalog.decode('', 'hex');
  v_part text;
  v_b bytea;
BEGIN
  IF p_subject IS NOT NULL THEN
    FOREACH v_part IN ARRAY p_subject LOOP
      v_b := pg_catalog.convert_to(v_part, 'UTF8');
      v_subject := v_subject || pg_catalog.int4send(pg_catalog.octet_length(v_b)) || v_b;
    END LOOP;
  END IF;
  FOREACH v_part IN ARRAY ARRAY[
    p_key_id::text,
    p_op,
    COALESCE(p_user, ''),
    COALESCE(p_session, ''),
    COALESCE((EXTRACT(EPOCH FROM p_reauth_at) * 1000000)::numeric(30, 0)::text, '')
  ] LOOP
    v_b := pg_catalog.convert_to(v_part, 'UTF8');
    v_msg := v_msg || pg_catalog.int4send(pg_catalog.octet_length(v_b)) || v_b;
  END LOOP;
  v_msg := v_msg || pg_catalog.int4send(pg_catalog.octet_length(v_subject)) || v_subject;
  v_b := pg_catalog.convert_to((EXTRACT(EPOCH FROM p_exp))::numeric(30, 0)::text, 'UTF8');
  RETURN v_msg || pg_catalog.int4send(pg_catalog.octet_length(v_b)) || v_b;
END
$$
"""

CTX_VERIFY_SIG = f"public.ctx_verify({CTX}, text, text, uuid, uuid, text[])"
_CTX_VERIFY_FN = r"""
CREATE FUNCTION public.ctx_verify(
  p_ctx public.ctx_proof, p_op text, p_mode text, p_user uuid, p_session uuid, p_subject text[]
) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $$
DECLARE
  v_now timestamptz := pg_catalog.clock_timestamp();
  v_uuid_re constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
  v_user_txt text;
  v_session_txt text;
  v_user uuid;
  v_session uuid;
  v_reauth timestamptz;
  v_status text;
  v_role text;
  v_key bytea;
  v_expected bytea;
  v_mac bytea;
  v_exp_s numeric;
  v_diff integer := 0;
  v_i integer;
BEGIN
  IF p_mode IS NULL OR p_mode NOT IN ('presession', 'session', 'reauth', 'admin', 'admin_reauth')
  THEN
    RAISE EXCEPTION 'ctx_verify: unknown mode' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF p_ctx IS NULL OR p_ctx.key_id IS NULL OR p_ctx.exp IS NULL OR p_ctx.mac IS NULL
     OR p_op IS NULL THEN
    RETURN false;
  END IF;
  -- Expiry window: clock <= exp <= clock + 120 s (60 s validity + 60 s skew).
  IF p_ctx.exp < v_now OR p_ctx.exp > v_now + interval '120 seconds' THEN
    RETURN false;
  END IF;
  v_exp_s := EXTRACT(EPOCH FROM p_ctx.exp);
  IF v_exp_s <> pg_catalog.trunc(v_exp_s) THEN
    RETURN false;
  END IF;
  SELECT k.key INTO v_key FROM public.gate_keys k
   WHERE k.key_id = p_ctx.key_id AND (k.retired_at IS NULL OR k.retired_at > v_now);
  IF v_key IS NULL THEN
    RETURN false;
  END IF;

  IF p_mode = 'presession' THEN
    v_user := p_user;
    v_session := p_session;
    v_reauth := NULL;
  ELSE
    -- Session modes: identity only from the GUCs, never from parameters.
    IF p_user IS NOT NULL OR p_session IS NOT NULL THEN
      RETURN false;
    END IF;
    v_user_txt := pg_catalog.current_setting('app.user_id', true);
    v_session_txt := pg_catalog.current_setting('app.session_id', true);
    IF v_user_txt IS NULL OR v_session_txt IS NULL
       OR v_user_txt !~ v_uuid_re OR v_session_txt !~ v_uuid_re THEN
      RETURN false;
    END IF;
    v_user := v_user_txt::uuid;
    v_session := v_session_txt::uuid;
    SELECT s.reauth_at INTO v_reauth FROM public.sessions s
     WHERE s.id = v_session AND s.user_id = v_user AND s.revoked_at IS NULL
       AND s.idle_expires_at > v_now AND s.absolute_expires_at > v_now;
    IF NOT FOUND THEN
      RETURN false;
    END IF;
    SELECT u.status, u.role INTO v_status, v_role FROM public.users u WHERE u.id = v_user;
    IF v_status IS DISTINCT FROM 'active' THEN
      RETURN false;
    END IF;
    IF p_mode IN ('reauth', 'admin_reauth')
       AND (v_reauth IS NULL OR v_reauth <= v_now - interval '5 minutes') THEN
      RETURN false;
    END IF;
    IF p_mode IN ('admin', 'admin_reauth') AND v_role IS DISTINCT FROM 'admin' THEN
      RETURN false;
    END IF;
  END IF;

  v_expected := ext.hmac(
    public.ctx_message(p_ctx.key_id, p_op, v_user::text, v_session::text, v_reauth,
                       p_subject, p_ctx.exp),
    v_key, 'sha256');
  v_mac := p_ctx.mac;
  IF pg_catalog.octet_length(v_mac) <> 32 OR pg_catalog.octet_length(v_expected) <> 32 THEN
    RETURN false;
  END IF;
  -- Fixed 32-iteration XOR-accumulate, no early exit; tested once after the loop.
  FOR v_i IN 0..31 LOOP
    v_diff := v_diff | (pg_catalog.get_byte(v_expected, v_i) # pg_catalog.get_byte(v_mac, v_i));
  END LOOP;
  RETURN v_diff = 0;
END
$$
"""

# --- Identity definers (3.6) --------------------------------------------------------------------

_HEX = "pg_catalog.encode({}, 'hex')"


def _verify(op_name: str, mode: str, user: str, session: str, subject: str) -> str:
    return (
        f"IF public.ctx_verify(p_ctx, '{op_name}', '{mode}', {user}, {session}, {subject}) "
        "IS NOT TRUE THEN"
    )


_SESSION_GUCS = """
  v_uid := pg_catalog.current_setting('app.user_id', true)::uuid;
  v_sid := pg_catalog.current_setting('app.session_id', true)::uuid;"""

SESSION_LOOKUP = (
    "public.session_lookup(bytea)",
    r"""
CREATE FUNCTION public.session_lookup(p_token_hash bytea)
RETURNS TABLE (o_session_id uuid, o_user_id uuid, o_role text, o_status text,
               o_email_verified boolean, o_idle_expires_at timestamptz,
               o_absolute_expires_at timestamptz, o_reauth_at timestamptz)
LANGUAGE sql STABLE AS $$
  SELECT s.id, s.user_id, u.role, u.status, u.email_verified_at IS NOT NULL,
         s.idle_expires_at, s.absolute_expires_at, s.reauth_at
    FROM public.sessions s JOIN public.users u ON u.id = s.user_id
   WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL
     AND s.idle_expires_at > pg_catalog.clock_timestamp()
     AND s.absolute_expires_at > pg_catalog.clock_timestamp()
     AND u.status = 'active'
$$
""",
    ["app_api"],
)

TOKEN_VERIFY = (
    "public.token_verify(text, bytea)",
    r"""
CREATE FUNCTION public.token_verify(p_purpose text, p_token_hash bytea) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.one_time_tokens t
     WHERE t.purpose = p_purpose AND t.token_hash = p_token_hash AND t.consumed_at IS NULL
       AND t.expires_at > pg_catalog.clock_timestamp())
$$
""",
    ["app_api"],
)

EMAIL_RECIPIENT_LOOKUP = (
    "public.email_recipient_lookup(text)",
    r"""
CREATE FUNCTION public.email_recipient_lookup(p_email_normalized text)
RETURNS TABLE (id uuid, email text, status text, email_verified boolean)
LANGUAGE sql STABLE AS $$
  SELECT u.id, u.email, u.status, u.email_verified_at IS NOT NULL
    FROM public.users u WHERE u.email_normalized = p_email_normalized
$$
""",
    ["app_worker"],
)

AUTH_LOOKUP_USER = (
    f"public.auth_lookup_user(text, {CTX})",
    rf"""
CREATE FUNCTION public.auth_lookup_user(p_email_normalized text, p_ctx public.ctx_proof)
RETURNS TABLE (o_user_id uuid, o_password_hash text, o_status text, o_role text,
               o_email_verified_at timestamptz)
LANGUAGE plpgsql AS $$
BEGIN
  {_verify("auth_lookup_user", "presession", "NULL", "NULL", "ARRAY[p_email_normalized]")}
    RETURN;
  END IF;
  RETURN QUERY
    SELECT u.id, u.password_hash, u.status, u.role, u.email_verified_at FROM public.users u
     WHERE u.email_normalized = p_email_normalized;
END
$$
""",
    ["app_api"],
)

USER_REGISTER = (
    f"public.user_register(uuid, text, text, text, bytea, uuid, uuid, bytea, {CTX})",
    rf"""
CREATE FUNCTION public.user_register(
  p_user_id uuid, p_email text, p_email_normalized text, p_password_hash text,
  p_invite_code_hash bytea, p_terms_document_id uuid, p_privacy_document_id uuid,
  p_verify_token_hash bytea, p_ctx public.ctx_proof
) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_mode text;
  v_invite uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  {
        _verify(
            "user_register",
            "presession",
            "NULL",
            "NULL",
            "ARRAY[p_email_normalized, " + _HEX.format("p_verify_token_hash") + "]",
        )
    }
    RETURN 'denied';
  END IF;
  SELECT s.registration_mode INTO v_mode FROM public.system_settings s WHERE s.id;
  IF v_mode IS NULL OR v_mode = 'closed' THEN
    RETURN 'closed';
  END IF;
  -- Invite first (RG2 L1): an uninvited request never reaches the exists branch, so it
  -- triggers no account-exists notice. Checked here, consumed below in the same transaction.
  IF v_mode = 'invite_only' AND NOT EXISTS (
       SELECT 1 FROM public.registration_invites i
        WHERE i.code_hash = p_invite_code_hash AND i.consumed_at IS NULL
          AND i.expires_at > v_now
          AND (i.email_normalized IS NULL OR i.email_normalized = p_email_normalized)) THEN
    RETURN 'invite_rejected';
  END IF;
  IF EXISTS (SELECT 1 FROM public.users u WHERE u.email_normalized = p_email_normalized) THEN
    RETURN 'exists';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.policy_documents d
                  WHERE d.id = p_terms_document_id AND d.kind = 'terms' AND d.is_current)
     OR NOT EXISTS (SELECT 1 FROM public.policy_documents d
                  WHERE d.id = p_privacy_document_id AND d.kind = 'privacy' AND d.is_current)
  THEN
    RETURN 'policy_mismatch';
  END IF;
  BEGIN
    IF v_mode = 'invite_only' THEN
      UPDATE public.registration_invites i SET consumed_at = v_now
       WHERE i.code_hash = p_invite_code_hash AND i.consumed_at IS NULL
         AND i.expires_at > v_now
         AND (i.email_normalized IS NULL OR i.email_normalized = p_email_normalized)
      RETURNING i.id INTO v_invite;
      IF v_invite IS NULL THEN
        RETURN 'invite_rejected';
      END IF;
    END IF;
    INSERT INTO public.users (id, email, email_normalized, password_hash, audit_principal_id)
    VALUES (p_user_id, p_email, p_email_normalized, p_password_hash,
            pg_catalog.gen_random_uuid());
    INSERT INTO public.policy_acceptances (id, user_id, policy_document_id, accepted_at)
    VALUES (pg_catalog.gen_random_uuid(), p_user_id, p_terms_document_id, v_now),
           (pg_catalog.gen_random_uuid(), p_user_id, p_privacy_document_id, v_now);
    INSERT INTO public.one_time_tokens (id, user_id, purpose, token_hash, expires_at, created_at)
    VALUES (pg_catalog.gen_random_uuid(), p_user_id, 'verify_email', p_verify_token_hash,
            v_now + interval '24 hours', v_now);
    PERFORM public.audit_append_identity(p_user_id, 'auth.registered', 'success', 'user',
                                         p_user_id, NULL, '{{}}'::jsonb);
  EXCEPTION WHEN unique_violation THEN
    RETURN 'exists';
  END;
  RETURN 'created';
END
$$
""",
    ["app_api"],
)

SESSION_CREATE = (
    f"public.session_create(uuid, uuid, bytea, text, {CTX})",
    rf"""
CREATE FUNCTION public.session_create(
  p_session_id uuid, p_user uuid, p_token_hash bytea, p_user_agent_summary text,
  p_ctx public.ctx_proof
) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  {
        _verify(
            "session_create",
            "presession",
            "p_user",
            "p_session_id",
            "ARRAY[" + _HEX.format("p_token_hash") + "]",
        )
    }
    RETURN 'denied';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.status = 'active') THEN
    RETURN 'denied';
  END IF;
  INSERT INTO public.sessions (id, user_id, token_hash, created_at, last_seen_at,
                               idle_expires_at, absolute_expires_at, user_agent_summary)
  VALUES (p_session_id, p_user, p_token_hash, v_now, v_now, v_now + interval '30 minutes',
          v_now + interval '8 hours', p_user_agent_summary);
  PERFORM public.audit_append_identity(p_user, 'auth.session_created', 'success', 'session',
                                       p_session_id, NULL, '{{}}'::jsonb);
  RETURN 'created';
END
$$
""",
    ["app_api"],
)

SESSION_TOUCH = (
    f"public.session_touch({CTX})",
    rf"""
CREATE FUNCTION public.session_touch(p_ctx public.ctx_proof) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_sid uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  {_verify("session_touch", "session", "NULL", "NULL", "ARRAY[]::text[]")}
    RETURN 'denied';
  END IF;{_SESSION_GUCS}
  UPDATE public.sessions s
     SET idle_expires_at = v_now + interval '30 minutes', last_seen_at = v_now
   WHERE s.id = v_sid AND s.user_id = v_uid AND s.last_seen_at < v_now - interval '1 minute';
  RETURN 'ok';
END
$$
""",
    ["app_api"],
)

SESSION_SET_REAUTH = (
    f"public.session_set_reauth({CTX})",
    rf"""
CREATE FUNCTION public.session_set_reauth(p_ctx public.ctx_proof) RETURNS timestamptz
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_sid uuid;
  v_at timestamptz;
BEGIN
  {_verify("session_set_reauth", "session", "NULL", "NULL", "ARRAY[]::text[]")}
    RETURN NULL;
  END IF;{_SESSION_GUCS}
  UPDATE public.sessions s SET reauth_at = pg_catalog.date_trunc('microseconds',
                                                                 pg_catalog.clock_timestamp())
   WHERE s.id = v_sid AND s.user_id = v_uid
  RETURNING s.reauth_at INTO v_at;
  PERFORM public.audit_append_identity(v_uid, 'auth.reauth_set', 'success', 'session', v_sid,
                                       NULL, '{{}}'::jsonb);
  RETURN v_at;
END
$$
""",
    ["app_api"],
)

SESSION_REVOKE = (
    f"public.session_revoke(uuid, {CTX})",
    rf"""
CREATE FUNCTION public.session_revoke(p_session uuid, p_ctx public.ctx_proof) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_sid uuid;
  v_hit uuid;
BEGIN
  {_verify("session_revoke", "session", "NULL", "NULL", "ARRAY[p_session::text]")}
    RETURN 'denied';
  END IF;{_SESSION_GUCS}
  UPDATE public.sessions s SET revoked_at = pg_catalog.clock_timestamp()
   WHERE s.id = p_session AND s.user_id = v_uid AND s.revoked_at IS NULL
  RETURNING s.id INTO v_hit;
  IF v_hit IS NULL THEN
    RETURN 'not_found';
  END IF;
  PERFORM public.audit_append_identity(v_uid,
    CASE WHEN p_session = v_sid THEN 'auth.logout' ELSE 'auth.session_revoked' END,
    'success', 'session', p_session, NULL, '{{}}'::jsonb);
  RETURN 'ok';
END
$$
""",
    ["app_api"],
)

SESSION_REVOKE_ALL = (
    f"public.session_revoke_all(boolean, {CTX})",
    rf"""
CREATE FUNCTION public.session_revoke_all(p_keep_current boolean, p_ctx public.ctx_proof)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_sid uuid;
BEGIN
  {_verify("session_revoke_all", "reauth", "NULL", "NULL", "ARRAY[]::text[]")}
    RETURN 'denied';
  END IF;{_SESSION_GUCS}
  UPDATE public.sessions s SET revoked_at = pg_catalog.clock_timestamp()
   WHERE s.user_id = v_uid AND s.revoked_at IS NULL
     AND (p_keep_current IS NOT TRUE OR s.id <> v_sid);
  PERFORM public.audit_append_identity(v_uid, 'auth.sessions_revoked_all', 'success', NULL,
                                       NULL, NULL, '{{}}'::jsonb);
  RETURN 'ok';
END
$$
""",
    ["app_api"],
)

TOKEN_ISSUE = (
    f"public.token_issue(text, text, bytea, {CTX})",
    rf"""
CREATE FUNCTION public.token_issue(
  p_purpose text, p_email_normalized text, p_token_hash bytea, p_ctx public.ctx_proof
) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  {
        _verify(
            "token_issue",
            "presession",
            "NULL",
            "NULL",
            "ARRAY[p_purpose, p_email_normalized, " + _HEX.format("p_token_hash") + "]",
        )
    }
    RETURN;
  END IF;
  IF p_purpose = 'verify_email' THEN
    SELECT u.id INTO v_uid FROM public.users u
     WHERE u.email_normalized = p_email_normalized AND u.status = 'active'
       AND u.email_verified_at IS NULL;
  ELSIF p_purpose = 'reset_password' THEN
    SELECT u.id INTO v_uid FROM public.users u
     WHERE u.email_normalized = p_email_normalized AND u.status = 'active';
  ELSE
    RETURN;
  END IF;
  IF v_uid IS NULL THEN
    RETURN;  -- unknown or ineligible: no-op, the caller cannot tell (3.6)
  END IF;
  UPDATE public.one_time_tokens t SET consumed_at = v_now
   WHERE t.user_id = v_uid AND t.purpose = p_purpose AND t.consumed_at IS NULL;
  INSERT INTO public.one_time_tokens (id, user_id, purpose, token_hash, expires_at, created_at)
  VALUES (pg_catalog.gen_random_uuid(), v_uid, p_purpose, p_token_hash,
          v_now + CASE WHEN p_purpose = 'reset_password' THEN interval '1 hour'
                       ELSE interval '24 hours' END, v_now);
END
$$
""",
    ["app_api"],
)

EMAIL_VERIFY_COMPLETE = (
    f"public.email_verify_complete(bytea, {CTX})",
    rf"""
CREATE FUNCTION public.email_verify_complete(p_token_hash bytea, p_ctx public.ctx_proof)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  {
        _verify(
            "email_verify_complete",
            "presession",
            "NULL",
            "NULL",
            "ARRAY[" + _HEX.format("p_token_hash") + "]",
        )
    }
    RETURN 'denied';
  END IF;
  UPDATE public.one_time_tokens t SET consumed_at = v_now
   WHERE t.token_hash = p_token_hash AND t.purpose = 'verify_email' AND t.consumed_at IS NULL
     AND t.expires_at > v_now
     AND EXISTS (SELECT 1 FROM public.users u WHERE u.id = t.user_id AND u.status = 'active')
  RETURNING t.user_id INTO v_uid;
  IF v_uid IS NULL THEN
    RETURN 'invalid';
  END IF;
  UPDATE public.sessions s SET revoked_at = v_now
   WHERE s.user_id = v_uid AND s.revoked_at IS NULL;
  UPDATE public.users u SET email_verified_at = COALESCE(u.email_verified_at, v_now),
                            updated_at = v_now
   WHERE u.id = v_uid;
  PERFORM public.audit_append_identity(v_uid, 'auth.email_verified', 'success', 'user', v_uid,
                                       NULL, '{{}}'::jsonb);
  RETURN 'ok';
END
$$
""",
    ["app_api"],
)

PASSWORD_RESET_COMPLETE = (
    f"public.password_reset_complete(bytea, text, {CTX})",
    rf"""
CREATE FUNCTION public.password_reset_complete(
  p_token_hash bytea, p_new_password_hash text, p_ctx public.ctx_proof
) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  {
        _verify(
            "password_reset_complete",
            "presession",
            "NULL",
            "NULL",
            "ARRAY[" + _HEX.format("p_token_hash") + "]",
        )
    }
    RETURN 'denied';
  END IF;
  UPDATE public.one_time_tokens t SET consumed_at = v_now
   WHERE t.token_hash = p_token_hash AND t.purpose = 'reset_password' AND t.consumed_at IS NULL
     AND t.expires_at > v_now
     AND EXISTS (SELECT 1 FROM public.users u WHERE u.id = t.user_id AND u.status = 'active')
  RETURNING t.user_id INTO v_uid;
  IF v_uid IS NULL THEN
    RETURN 'invalid';
  END IF;
  UPDATE public.one_time_tokens t SET consumed_at = v_now
   WHERE t.user_id = v_uid AND t.purpose = 'reset_password' AND t.consumed_at IS NULL;
  UPDATE public.sessions s SET revoked_at = v_now
   WHERE s.user_id = v_uid AND s.revoked_at IS NULL;
  UPDATE public.users u SET password_hash = p_new_password_hash, updated_at = v_now
   WHERE u.id = v_uid;
  PERFORM public.audit_append_identity(v_uid, 'auth.password_reset', 'success', 'user', v_uid,
                                       NULL, '{{}}'::jsonb);
  RETURN 'ok';
END
$$
""",
    ["app_api"],
)

PASSWORD_CHANGE = (
    f"public.password_change(text, uuid, bytea, {CTX})",
    rf"""
CREATE FUNCTION public.password_change(
  p_new_password_hash text, p_new_session_id uuid, p_new_token_hash bytea,
  p_ctx public.ctx_proof
) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_sid uuid;
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  {
        _verify(
            "password_change",
            "reauth",
            "NULL",
            "NULL",
            "ARRAY[p_new_session_id::text, " + _HEX.format("p_new_token_hash") + "]",
        )
    }
    RETURN 'denied';
  END IF;{_SESSION_GUCS}
  UPDATE public.sessions s SET revoked_at = v_now
   WHERE s.user_id = v_uid AND s.revoked_at IS NULL;
  UPDATE public.users u SET password_hash = p_new_password_hash, updated_at = v_now
   WHERE u.id = v_uid;
  INSERT INTO public.sessions (id, user_id, token_hash, created_at, last_seen_at,
                               idle_expires_at, absolute_expires_at)
  VALUES (p_new_session_id, v_uid, p_new_token_hash, v_now, v_now,
          v_now + interval '30 minutes', v_now + interval '8 hours');
  PERFORM public.audit_append_identity(v_uid, 'auth.password_changed', 'success', 'user', v_uid,
                                       NULL, '{{}}'::jsonb);
  RETURN 'ok';
END
$$
""",
    ["app_api"],
)

PURGE_EXPIRED_AUTH = (
    "public.purge_expired_auth()",
    r"""
CREATE FUNCTION public.purge_expired_auth()
RETURNS TABLE (o_sessions bigint, o_tokens bigint, o_invites bigint)
LANGUAGE plpgsql AS $$
DECLARE
  v_cutoff timestamptz := pg_catalog.clock_timestamp() - interval '7 days';
BEGIN
  DELETE FROM public.sessions s
   WHERE s.absolute_expires_at < v_cutoff OR s.idle_expires_at < v_cutoff
      OR s.revoked_at < v_cutoff;
  GET DIAGNOSTICS o_sessions = ROW_COUNT;
  DELETE FROM public.one_time_tokens t WHERE t.expires_at < v_cutoff;
  GET DIAGNOSTICS o_tokens = ROW_COUNT;
  DELETE FROM public.registration_invites i
   WHERE i.expires_at < pg_catalog.clock_timestamp() OR i.consumed_at < v_cutoff;
  GET DIAGNOSTICS o_invites = ROW_COUNT;
  RETURN NEXT;
END
$$
""",
    ["app_worker"],
)

RATE_LIMIT_HIT = (
    "public.rate_limit_hit(text, bytea, timestamptz, interval)",
    rf"""
CREATE FUNCTION public.rate_limit_hit(
  p_scope text, p_key_hash bytea, p_window_start timestamptz, p_window interval
) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
  v_secs numeric;
  v_current timestamptz;
  v_count integer;
BEGIN
  IF p_scope IS NULL OR p_scope NOT IN {_in(RATE_LIMIT_SCOPES)} THEN
    RAISE EXCEPTION 'rate_limit_hit: scope not allowed' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF p_window IS NULL OR p_window < interval '1 second' OR p_window > interval '1 day' THEN
    RAISE EXCEPTION 'rate_limit_hit: window not allowed'
      USING ERRCODE = 'invalid_parameter_value';
  END IF;
  v_secs := EXTRACT(EPOCH FROM p_window);
  v_current := pg_catalog.to_timestamp(
    pg_catalog.floor(EXTRACT(EPOCH FROM pg_catalog.clock_timestamp()) / v_secs) * v_secs);
  IF p_window_start IS DISTINCT FROM v_current THEN
    RAISE EXCEPTION 'rate_limit_hit: not the current window'
      USING ERRCODE = 'invalid_parameter_value';
  END IF;
  INSERT INTO public.rate_limit_buckets (scope, key_hash, window_start, count)
  VALUES (p_scope, p_key_hash, p_window_start, 1)
  ON CONFLICT (scope, key_hash, window_start)
  DO UPDATE SET count = public.rate_limit_buckets.count + 1
  RETURNING public.rate_limit_buckets.count INTO v_count;
  RETURN v_count;
END
$$
""",
    ["app_api"],
)

RATE_LIMIT_PURGE = (
    "public.rate_limit_purge()",
    r"""
CREATE FUNCTION public.rate_limit_purge() RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_n bigint;
BEGIN
  -- Longest configured window is 1 day (rate_limit_hit refuses longer); keep one more day.
  DELETE FROM public.rate_limit_buckets b
   WHERE b.window_start < pg_catalog.clock_timestamp() - interval '2 days';
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n;
END
$$
""",
    ["app_worker"],
)

IDENTITY_DEFINERS = (
    SESSION_LOOKUP,
    TOKEN_VERIFY,
    EMAIL_RECIPIENT_LOOKUP,
    AUTH_LOOKUP_USER,
    USER_REGISTER,
    SESSION_CREATE,
    SESSION_TOUCH,
    SESSION_SET_REAUTH,
    SESSION_REVOKE,
    SESSION_REVOKE_ALL,
    TOKEN_ISSUE,
    EMAIL_VERIFY_COMPLETE,
    PASSWORD_RESET_COMPLETE,
    PASSWORD_CHANGE,
    PURGE_EXPIRED_AUTH,
)


def _triggers() -> None:
    op.execute(_USERS_GUARD_FN)
    harden_invoker_function("public.users_guard()")
    create_trigger("users_guard", "users", "BEFORE INSERT OR UPDATE", "public.users_guard")
    # The trigger is created while app_migrator still owns the function (EXECUTE is checked at
    # CREATE TRIGGER); the template then moves it to audit_owner with no EXECUTE grant.
    op.execute(_CREATE_PRINCIPAL_FN)
    create_trigger(
        "users_create_principal", "users", "AFTER INSERT", "public.users_create_principal"
    )
    harden_internal_definer_function("public.users_create_principal()", "audit_owner")
    for table in TABLES:
        block_truncate(table)


def _functions() -> None:
    # ctx_message: invoker helper owned by gate_owner; nobody else may execute it.
    op.execute(_CTX_MESSAGE_FN)
    harden_invoker_function(CTX_MESSAGE_SIG)
    op.execute("GRANT CREATE ON SCHEMA public TO gate_owner")
    op.execute(f"ALTER FUNCTION {CTX_MESSAGE_SIG} OWNER TO gate_owner")
    op.execute("REVOKE CREATE ON SCHEMA public FROM gate_owner")
    op.execute(_CTX_VERIFY_FN)
    harden_definer_function(CTX_VERIFY_SIG, "gate_owner", ["identity_owner", "admin_owner"])
    for signature, sql, grantees in IDENTITY_DEFINERS:
        op.execute(sql)
        harden_definer_function(signature, "identity_owner", grantees)
    for signature, sql, grantees in (RATE_LIMIT_HIT, RATE_LIMIT_PURGE):
        op.execute(sql)
        harden_definer_function(signature, "limiter_owner", grantees)


def upgrade() -> None:
    _create_tables()
    _seed_policies()
    _grants()
    _triggers()
    _functions()


def downgrade() -> None:
    for signature, _sql, _g in (RATE_LIMIT_PURGE, RATE_LIMIT_HIT, *reversed(IDENTITY_DEFINERS)):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute(f"DROP FUNCTION {CTX_VERIFY_SIG}")
    op.execute(f"DROP FUNCTION {CTX_MESSAGE_SIG}")
    op.execute(
        "ALTER TABLE public.audit_principals DROP CONSTRAINT fk_audit_principals_user_id_users"
    )
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE public.{table}")
    op.execute("DROP FUNCTION public.users_create_principal()")
    op.execute("DROP FUNCTION public.users_guard()")
    op.execute("DROP TYPE public.ctx_proof")
