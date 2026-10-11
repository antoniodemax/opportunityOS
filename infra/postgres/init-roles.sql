-- Opportunity OS: LOCAL role bootstrap (P1-T02). See infra/postgres/README.md.
--
-- Runs ONCE, only when the Postgres data volume is empty, through the official image's
-- /docker-entrypoint-initdb.d hook (psql as POSTGRES_USER, ON_ERROR_STOP=1, connected to
-- POSTGRES_DB). Passwords come from the container environment via psql \getenv
-- (PostgreSQL >= 15); they are local-only, NON-SECRET development values from .env.
-- Production roles are created by the owner through the bootstrap doc (P1-T29), never here.
--
-- Role model: docs/DATABASE_SCHEMA.md section 2.1 (single source of truth).
-- Grants on tables/functions are NOT made here: they arrive with migrations (P1-T03+,
-- infra/postgres/grants.sql and backend/migrations/helpers.py).

\getenv migrator_password APP_MIGRATOR_DB_PASSWORD
\getenv api_password APP_API_DB_PASSWORD
\getenv worker_password APP_WORKER_DB_PASSWORD
\getenv app_db POSTGRES_DB

-- Fail the init (ON_ERROR_STOP) when any value is unset or empty; never create a
-- passwordless login role.
\if :{?migrator_password}
\else
  DO $$ BEGIN RAISE EXCEPTION 'init-roles: APP_MIGRATOR_DB_PASSWORD is not set'; END $$;
\endif
\if :{?api_password}
\else
  DO $$ BEGIN RAISE EXCEPTION 'init-roles: APP_API_DB_PASSWORD is not set'; END $$;
\endif
\if :{?worker_password}
\else
  DO $$ BEGIN RAISE EXCEPTION 'init-roles: APP_WORKER_DB_PASSWORD is not set'; END $$;
\endif
\if :{?app_db}
\else
  DO $$ BEGIN RAISE EXCEPTION 'init-roles: POSTGRES_DB is not set'; END $$;
\endif
SELECT (:'migrator_password' = '' OR :'api_password' = '' OR :'worker_password' = '') AS any_password_empty \gset
\if :any_password_empty
  DO $$ BEGIN RAISE EXCEPTION 'init-roles: an APP_*_DB_PASSWORD value is empty'; END $$;
\endif

-- Login roles. None is superuser, none bypasses RLS, none can create roles/databases.
CREATE ROLE app_migrator LOGIN PASSWORD :'migrator_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE app_api LOGIN PASSWORD :'api_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE app_worker LOGIN PASSWORD :'worker_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- NOLOGIN owner roles for SECURITY DEFINER functions (DATABASE_SCHEMA 2.1/2.4).
-- app_api / app_worker are NOT members of any of them.
CREATE ROLE gate_owner     NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE identity_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE audit_owner    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE purge_owner    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE admin_owner    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE limiter_owner  NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- app_migrator owns the application database (and therefore schema public, which is
-- owned by pg_database_owner since PostgreSQL 15) and runs all DDL.
ALTER DATABASE :"app_db" OWNER TO app_migrator;

-- Hardening that P1-T03 assigns to this bootstrap (IMPLEMENTATION_PLAN P1-T03 item 2).
REVOKE TEMPORARY ON DATABASE :"app_db" FROM PUBLIC;
-- The database owner holds TEMPORARY through the owner's default ACL; migrations never need
-- temp tables (P1-T02 review F8).
REVOKE TEMPORARY ON DATABASE :"app_db" FROM app_migrator;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator REVOKE TRUNCATE ON TABLES FROM PUBLIC, app_api, app_worker;

-- Per-role timeouts (DATABASE_SCHEMA 2.1 M-5; proposed values, DECISIONS D-009).
ALTER ROLE app_api SET lock_timeout = '3s';
ALTER ROLE app_api SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE app_api SET statement_timeout = '15s';
ALTER ROLE app_worker SET lock_timeout = '3s';
ALTER ROLE app_worker SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE app_worker SET statement_timeout = '120s';

-- log_parameter_max_length_on_error has `user` context (any session may SET it), so it is
-- also pinned per role; pools RESET ALL on check-in (DATABASE_SCHEMA 2.1, P1-T02 review F2).
ALTER ROLE app_api SET log_parameter_max_length_on_error = 0;
ALTER ROLE app_worker SET log_parameter_max_length_on_error = 0;
