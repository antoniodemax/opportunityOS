"""Throwaway spike schema (P1-T06), applied as app_migrator on top of ``alembic upgrade head``.

Minimal stand-ins for DATABASE_SCHEMA 3.1 users, 3.2 sessions, 3.3 one_time_tokens, a class-U
table (``notes``, standing in for profiles), 6.2 audit_events, 6.4 gate_keys, plus the 2.5
context proof (``ctx_proof``, ``ctx_message``, ``ctx_verify``) and the 3.6 pre-auth definers.
Every object goes through ``migrations/helpers.py`` (the same helpers the real migrations use),
so the spike also exercises them. Columns are trimmed to what the mechanisms need; the real
definitions arrive with P1-T07/T09/T10.

Conventions inside function bodies (checked by ``definer_lint``): every relation and function is
schema-qualified (``public.``, ``pg_catalog.``, ``ext.``); variables are ``v_*``, parameters
``p_*``, OUT columns ``o_*``.
"""

from __future__ import annotations

from migrations.helpers import (
    block_truncate_sql,
    create_trigger_sql,
    enable_user_rls_sql,
    grant_app_roles_sql,
    harden_definer_function_sql,
    harden_invoker_function_sql,
    owner_policy_sql,
)

TABLES = [
    """
    CREATE TABLE public.users (
      id uuid PRIMARY KEY,
      email text NOT NULL,
      email_normalized text NOT NULL UNIQUE,
      password_hash text NOT NULL,
      role text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
      email_verified_at timestamptz NULL,
      status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'deletion_requested')),
      profile_revision integer NOT NULL DEFAULT 0,
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE public.sessions (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES public.users (id) ON DELETE CASCADE,
      token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
      revoked_at timestamptz NULL,
      idle_expires_at timestamptz NOT NULL,
      absolute_expires_at timestamptz NOT NULL,
      reauth_at timestamptz NULL,
      created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE public.one_time_tokens (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES public.users (id) ON DELETE CASCADE,
      purpose text NOT NULL CHECK (purpose IN ('verify_email', 'reset_password')),
      token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
      expires_at timestamptz NOT NULL,
      consumed_at timestamptz NULL,
      created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE public.notes (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES public.users (id) ON DELETE CASCADE,
      body text NOT NULL
    )
    """,
    """
    CREATE TABLE public.audit_events (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      scope_user uuid NULL,
      action text NOT NULL,
      occurred_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE public.gate_keys (
      key_id smallint PRIMARY KEY,
      key bytea NOT NULL CHECK (octet_length(key) = 32),
      created_at timestamptz NOT NULL DEFAULT now(),
      retired_at timestamptz NULL
    )
    """,
    "CREATE TYPE public.ctx_proof AS (key_id smallint, exp timestamptz, mac bytea)",
]

USER_COLUMNS_FOR_API = (
    "id, email, email_normalized, role, email_verified_at, status, profile_revision, "
    "created_at, updated_at"
)  # every column except password_hash (2.1)
# every column except token_hash
SESSION_COLUMNS_FOR_API = (
    "id, user_id, revoked_at, idle_expires_at, absolute_expires_at, reauth_at, created_at"
)
TOKEN_COLUMNS_FOR_API = "id, user_id, purpose, expires_at, consumed_at, created_at"


def _grants() -> list[str]:
    s: list[str] = []
    s += grant_app_roles_sql(
        "users",
        api=[f"SELECT ({USER_COLUMNS_FOR_API})", "UPDATE (profile_revision, updated_at)"],
        worker=["SELECT (id, email, email_normalized, status)"],
    )
    s += grant_app_roles_sql("sessions", api=[f"SELECT ({SESSION_COLUMNS_FOR_API})"])
    s += grant_app_roles_sql("one_time_tokens", api=[f"SELECT ({TOKEN_COLUMNS_FOR_API})"])
    s += grant_app_roles_sql(
        "notes", api=["SELECT", "INSERT", "UPDATE", "DELETE"], worker=["SELECT"]
    )
    s += grant_app_roles_sql("audit_events", api=["SELECT"], worker=["SELECT"])
    s += grant_app_roles_sql("gate_keys")  # nothing for either app role (SEC-DB-15)
    # Owner roles: only what their functions need (2.1 owner table).
    s += [
        "GRANT SELECT (id, user_id, revoked_at, idle_expires_at, absolute_expires_at, "
        "reauth_at) ON public.sessions TO gate_owner",
        "GRANT SELECT (id, status, role) ON public.users TO gate_owner",
        "GRANT SELECT ON public.gate_keys TO gate_owner",
        "GRANT SELECT, INSERT, UPDATE ON public.users, public.sessions, public.one_time_tokens "
        "TO identity_owner",
        "GRANT INSERT, SELECT ON public.audit_events TO audit_owner",
        "GRANT SELECT ON public.notes TO limiter_owner",  # throwaway template definer only
    ]
    return s


def _rls() -> list[str]:
    s: list[str] = []
    s += enable_user_rls_sql("users", column="id")
    for table in ("sessions", "one_time_tokens", "notes"):
        s += enable_user_rls_sql(table)
    for table in ("users", "sessions"):
        s += owner_policy_sql(table, "gate_owner")
    for table in ("users", "sessions", "one_time_tokens"):
        s += owner_policy_sql(table, "identity_owner")
    s += owner_policy_sql("notes", "limiter_owner")
    return s


USERS_GUARD = r"""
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
      NEW.email_normalized, NEW.id)
     IS DISTINCT FROM (OLD.role, OLD.email_verified_at, OLD.status, OLD.password_hash,
      OLD.email, OLD.email_normalized, OLD.id)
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

# DATABASE_SCHEMA 2.5 message encoding. Invoker helper owned by gate_owner (EXECUTE: owner only).
CTX_MESSAGE = r"""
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

# Returns true only for a valid proof; never NULL; callers test ``IS NOT TRUE`` -> denied.
CTX_VERIFY = r"""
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

SESSION_LOOKUP = r"""
CREATE FUNCTION public.session_lookup(p_token_hash bytea)
RETURNS TABLE (o_session_id uuid, o_user_id uuid, o_role text, o_status text,
               o_email_verified boolean, o_reauth_at timestamptz)
LANGUAGE sql STABLE AS $$
  SELECT s.id, s.user_id, u.role, u.status, u.email_verified_at IS NOT NULL, s.reauth_at
    FROM public.sessions s JOIN public.users u ON u.id = s.user_id
   WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL
     AND s.idle_expires_at > pg_catalog.clock_timestamp()
     AND s.absolute_expires_at > pg_catalog.clock_timestamp()
     AND u.status = 'active'
$$
"""

TOKEN_VERIFY = r"""
CREATE FUNCTION public.token_verify(p_purpose text, p_token_hash bytea) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.one_time_tokens t
     WHERE t.purpose = p_purpose AND t.token_hash = p_token_hash AND t.consumed_at IS NULL
       AND t.expires_at > pg_catalog.clock_timestamp())
$$
"""

AUTH_LOOKUP_USER = r"""
CREATE FUNCTION public.auth_lookup_user(p_email_normalized text, p_ctx public.ctx_proof)
RETURNS TABLE (o_user_id uuid, o_password_hash text, o_status text)
LANGUAGE plpgsql AS $$
BEGIN
  IF public.ctx_verify(p_ctx, 'auth_lookup_user', 'presession', NULL, NULL,
                       ARRAY[p_email_normalized]) IS NOT TRUE THEN
    RETURN;
  END IF;
  RETURN QUERY
    SELECT u.id, u.password_hash, u.status FROM public.users u
     WHERE u.email_normalized = p_email_normalized;
END
$$
"""

SESSION_TOUCH = r"""
CREATE FUNCTION public.session_touch(p_ctx public.ctx_proof) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
  v_uid uuid;
  v_sid uuid;
BEGIN
  IF public.ctx_verify(p_ctx, 'session_touch', 'session', NULL, NULL, ARRAY[]::text[])
     IS NOT TRUE THEN
    RETURN 'denied';
  END IF;
  v_uid := pg_catalog.current_setting('app.user_id', true)::uuid;
  v_sid := pg_catalog.current_setting('app.session_id', true)::uuid;
  UPDATE public.sessions s
     SET idle_expires_at = pg_catalog.clock_timestamp() + interval '30 minutes'
   WHERE s.id = v_sid AND s.user_id = v_uid;
  RETURN 'ok';
END
$$
"""

AUDIT_APPEND = r"""
CREATE FUNCTION public.audit_append(p_action text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  v_uid text := pg_catalog.current_setting('app.user_id', true);
BEGIN
  IF v_uid IS NULL OR v_uid = '' THEN
    RAISE EXCEPTION 'audit_append: app.user_id is not set'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_action IS NULL OR p_action NOT IN ('profile.updated', 'spike.probe') THEN
    RAISE EXCEPTION 'audit_append: action not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  INSERT INTO public.audit_events (scope_user, action) VALUES (v_uid::uuid, p_action);
END
$$
"""

AUDIT_APPEND_IDENTITY = r"""
CREATE FUNCTION public.audit_append_identity(p_user uuid, p_action text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF p_action IS NULL OR p_action NOT IN ('auth.logout', 'auth.session_created') THEN
    RAISE EXCEPTION 'audit_append_identity: action not allowed'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  INSERT INTO public.audit_events (scope_user, action) VALUES (p_user, p_action);
END
$$
"""

TEMPLATE_DEFINER = r"""
CREATE FUNCTION public.spike_note_count() RETURNS bigint LANGUAGE sql STABLE AS $$
  SELECT pg_catalog.count(*) FROM public.notes n
   WHERE n.user_id = NULLIF(pg_catalog.current_setting('app.user_id', true), '')::uuid
$$
"""

# (create statement, signature, owner, EXECUTE grantees) -- DATABASE_SCHEMA 2.4 grantees.
DEFINERS: list[tuple[str, str, str, list[str]]] = [
    (
        CTX_VERIFY,
        "public.ctx_verify(public.ctx_proof, text, text, uuid, uuid, text[])",
        "gate_owner",
        ["identity_owner", "admin_owner"],
    ),
    (SESSION_LOOKUP, "public.session_lookup(bytea)", "identity_owner", ["app_api"]),
    (TOKEN_VERIFY, "public.token_verify(text, bytea)", "identity_owner", ["app_api"]),
    (
        AUTH_LOOKUP_USER,
        "public.auth_lookup_user(text, public.ctx_proof)",
        "identity_owner",
        ["app_api"],
    ),
    (SESSION_TOUCH, "public.session_touch(public.ctx_proof)", "identity_owner", ["app_api"]),
    (AUDIT_APPEND, "public.audit_append(text)", "audit_owner", ["app_api", "app_worker"]),
    (
        AUDIT_APPEND_IDENTITY,
        "public.audit_append_identity(uuid, text)",
        "audit_owner",
        ["identity_owner"],
    ),
    (TEMPLATE_DEFINER, "public.spike_note_count()", "limiter_owner", ["app_api"]),
]

CTX_MESSAGE_SIG = "public.ctx_message(smallint, text, text, text, timestamptz, text[], timestamptz)"


def statements() -> list[str]:
    s: list[str] = [*TABLES, *_grants(), *_rls()]
    s += [USERS_GUARD, *harden_invoker_function_sql("public.users_guard()")]
    s += create_trigger_sql("users_guard", "users", "BEFORE INSERT OR UPDATE", "public.users_guard")
    for table in ("users", "sessions", "one_time_tokens", "notes", "audit_events", "gate_keys"):
        s += block_truncate_sql(table)
    # ctx_message: invoker, owned by gate_owner, EXECUTE for nobody else.
    s += [CTX_MESSAGE, *harden_invoker_function_sql(CTX_MESSAGE_SIG)]
    s += [
        "GRANT CREATE ON SCHEMA public TO gate_owner",
        f"ALTER FUNCTION {CTX_MESSAGE_SIG} OWNER TO gate_owner",
        "REVOKE CREATE ON SCHEMA public FROM gate_owner",
    ]
    for create, signature, owner, grantees in DEFINERS:
        s += [create, *harden_definer_function_sql(signature, owner, grantees)]
    return s
