-- Opportunity OS: privileged, IDEMPOTENT grant bootstrap (P1-T03; DATABASE_SCHEMA 2.1, 11.6).
--
-- Run as a superuser (local) or the managed provider's admin role (P1-T29), connected to the
-- APPLICATION database, AFTER the roles exist (local: init-roles.sql; managed host: the
-- bootstrap doc). Plain SQL only (no psql meta-commands), so it runs unchanged from psql
-- (`psql -v ON_ERROR_STOP=1 -d <db> -f grants.sql`), from the Compose init hook
-- (mounted as 20-grants.sql) and from the migration test harness, which applies it to every
-- scratch database it creates (TEST_STRATEGY 4.2: the suite exercises the bootstrap).
-- Re-running it re-asserts the same state; it never creates roles and holds no password.
--
-- Table and function grants are NOT here: they live in migrations (backend/migrations/helpers.py
-- grant_app_roles / harden_definer_function), which app_migrator can run without superuser.

-- Database ownership: app_migrator owns the database (and so schema public through
-- pg_database_owner) and runs all DDL.
DO $$
BEGIN
  EXECUTE format('ALTER DATABASE %I OWNER TO app_migrator', current_database());
  -- No role may create temp objects (M-1: no pg_temp shadowing). The owner's implicit TEMP is
  -- revoked too (hygiene: as owner app_migrator could re-grant it to itself).
  EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM app_migrator', current_database());
END
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- L-1, defense in depth: a NO-OP today. PostgreSQL's built-in defaults never grant TRUNCATE (or
-- anything) on new tables to PUBLIC or other roles, so this revokes nothing; it only records the
-- intent and would neutralise a future ALTER DEFAULT PRIVILEGES ... GRANT mistake. The real
-- controls are the exact per-table grants of migrations/helpers.py grant_app_roles (which
-- REVOKE ALL first) and the BEFORE TRUNCATE trigger (block_truncate), both tested.
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator
  REVOKE TRUNCATE ON TABLES FROM PUBLIC, app_api, app_worker;

-- P1-T03 decision (ALTER ... OWNER TO <owner role>): app_migrator is a member of each NOLOGIN
-- owner role with SET only. SET TRUE lets it run ALTER FUNCTION ... OWNER TO <owner> and
-- SET ROLE <owner> (both require it); INHERIT FALSE means it gains none of the owner roles'
-- privileges or RLS policies implicitly; ADMIN FALSE means it cannot grant the roles on.
-- app_api and app_worker are members of no role at all (SEC-DB-10).
GRANT gate_owner, identity_owner, audit_owner, purge_owner, admin_owner, limiter_owner
  TO app_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE;

-- Per-role timeouts (DATABASE_SCHEMA 2.1 M-5; proposed values, DECISIONS D-009).
ALTER ROLE app_api SET lock_timeout = '3s';
ALTER ROLE app_api SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE app_api SET statement_timeout = '15s';
ALTER ROLE app_worker SET lock_timeout = '3s';
ALTER ROLE app_worker SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE app_worker SET statement_timeout = '120s';

-- log_parameter_max_length_on_error has `user` context (any session may SET it), so it is also
-- pinned per role; the pools RESET ALL on check-in (SEC-DB-27). The other logging settings are
-- superuser-context and are set at server level only (compose.yaml / managed parameter group).
ALTER ROLE app_api SET log_parameter_max_length_on_error = 0;
ALTER ROLE app_worker SET log_parameter_max_length_on_error = 0;
