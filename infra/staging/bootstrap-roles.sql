-- Opportunity OS: MANAGED-HOST role bootstrap (P1-T29; DATABASE_SCHEMA 2.1 and 11 rule 6).
-- PREPARED ONLY. Run once by the OWNER with the provider's admin credential, after B-01
-- (host chosen) and B-02 (resources authorized). Never run by CI or by an agent.
--
-- No role password is ever sent to the server by this script: the login roles are created
-- WITHOUT a password (they cannot log in yet) and the owner sets each one afterwards with
-- psql's \password, which computes the SCRAM verifier on the client (step 6 below).
--
-- Usage (owner machine; connection only through libpq environment variables, nothing secret
-- in argv or shell history):
--   export PGHOST=<provider host> PGPORT=<port> PGDATABASE=<app database> \
--          PGUSER=<provider admin role> PGSSLMODE=require APP_DB_NAME=<app database>
--   read -rs PGPASSWORD && export PGPASSWORD     # provider admin password, typed, not echoed
--   psql -X -v ON_ERROR_STOP=1 -f infra/staging/bootstrap-roles.sql
--   unset PGPASSWORD
--
-- Requirements: psql >= 15 (\getenv), server >= 16 (GRANT ... WITH INHERIT/SET options),
-- connected to the APPLICATION database named in APP_DB_NAME (refused otherwise). The admin
-- role does NOT need to be a superuser: it needs CREATEROLE and CREATEDB and must own (or be
-- able to alter) the application database. Rehearsed against a non-superuser admin on a scratch
-- postgres:17.11 container (infra/staging/checklist.md, "Rehearsal evidence").
--
-- What it does, in ONE transaction (all or nothing):
--   1. read-only preflight: database name, server version, pgcrypto absent and installable as
--      trusted, roles not yet present;
--   2. creates the same roles as infra/postgres/init-roles.sql (login: app_migrator, app_api,
--      app_worker, all WITHOUT a password; NOLOGIN owners), none SUPERUSER, none BYPASSRLS;
--      createrole_self_grant is forced empty for the transaction, so a provider default of
--      'set, inherit' cannot give the admin implicit membership in the new roles;
--   3. non-superuser admin only: temporarily makes itself a member of app_migrator WITH
--      INHERIT TRUE, SET TRUE and gives app_migrator CREATEDB. Needed because (a) ALTER
--      DATABASE ... OWNER TO requires SET on the new owner and the new owner's CREATEDB, and
--      (b) once app_migrator owns the database, REVOKE TEMPORARY ... FROM PUBLIC and ALTER
--      DEFAULT PRIVILEGES FOR ROLE app_migrator only take effect for a role holding
--      app_migrator's privileges. Rehearsal finding (2026-10-14): with SET-only membership
--      grants.sql FAILED at ALTER DEFAULT PRIVILEGES ("permission denied to change default
--      privileges") and REVOKE TEMPORARY FROM PUBLIC was a silent no-op ("no privileges could
--      be revoked");
--   4. runs infra/postgres/grants.sql UNCHANGED (database owner, TEMP/CREATE revocations,
--      owner-role membership with SET only, per-role timeouts, per-role logging pin);
--   5. removes the temporary CREATEDB and membership, then ASSERTS the end state and raises
--      (rolling everything back) if anything is off;
--   6. (owner, after COMMIT, interactive psql) set the three passwords with \password.
-- Server-level logging settings are NOT set here (they are not role-settable on managed
-- hosts): set them in the provider's parameter group first (checklist.md C2).

\set ON_ERROR_STOP on

\getenv expected_db APP_DB_NAME
\if :{?expected_db}
\else
  \echo 'bootstrap: APP_DB_NAME is not set (the name of the application database)'
  DO $$ BEGIN RAISE EXCEPTION 'bootstrap refused (reason above); nothing was changed'; END $$;
\endif

-- 1. Read-only preflight ---------------------------------------------------------------------
SELECT
  (current_database() <> :'expected_db') AS wrong_db,
  (current_setting('server_version_num')::int < 160000) AS too_old,
  EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pgcrypto') AS pgcrypto_installed,
  NOT EXISTS (SELECT 1 FROM pg_available_extension_versions
              WHERE name = 'pgcrypto' AND trusted) AS pgcrypto_not_trusted,
  EXISTS (SELECT 1 FROM pg_roles WHERE rolname IN ('app_migrator', 'app_api', 'app_worker',
          'gate_owner', 'identity_owner', 'audit_owner', 'purge_owner', 'admin_owner',
          'limiter_owner')) AS roles_exist,
  (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS is_super
\gset

\if :wrong_db
  \echo 'bootstrap: connected to a different database than APP_DB_NAME'
  DO $$ BEGIN RAISE EXCEPTION 'bootstrap refused (reason above); nothing was changed'; END $$;
\endif
\if :too_old
  \echo 'bootstrap: PostgreSQL 16 or newer is required (GRANT ... WITH INHERIT FALSE, SET TRUE)'
  DO $$ BEGIN RAISE EXCEPTION 'bootstrap refused (reason above); nothing was changed'; END $$;
\endif
\if :roles_exist
  \echo 'bootstrap: application roles already exist. This script runs once; to re-assert'
  \echo '  grants see checklist.md C6 (grants.sql needs the same temporary membership on a'
  \echo '  non-superuser admin); to change a password use psql \\password. Nothing was changed.'
  DO $$ BEGIN RAISE EXCEPTION 'bootstrap refused (reason above); nothing was changed'; END $$;
\endif
\if :pgcrypto_installed
  \echo 'bootstrap: pgcrypto is already installed in this database. Migration 0001 runs'
  \echo '  CREATE EXTENSION pgcrypto WITH SCHEMA ext and would fail. Drop it (if nothing uses it)'
  \echo '  or ask the provider; do not edit migration 0001 (frozen). Nothing was changed.'
  DO $$ BEGIN RAISE EXCEPTION 'bootstrap refused (reason above); nothing was changed'; END $$;
\endif
\if :pgcrypto_not_trusted
  \echo 'bootstrap: pgcrypto is not available as a TRUSTED extension on this host, so'
  \echo '  app_migrator (database owner, not superuser) cannot install it. Nothing was changed.'
  DO $$ BEGIN RAISE EXCEPTION 'bootstrap refused (reason above); nothing was changed'; END $$;
\endif

-- 2-5. Writes, one transaction ---------------------------------------------------------------
BEGIN;
SET LOCAL password_encryption = 'scram-sha-256';
SET LOCAL createrole_self_grant = '';

-- Login roles WITHOUT a password: they cannot authenticate until step 6.
CREATE ROLE app_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE app_api      LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE app_worker   LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

CREATE ROLE gate_owner     NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE identity_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE audit_owner    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE purge_owner    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE admin_owner    NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE limiter_owner  NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

\if :is_super
\else
GRANT app_migrator TO CURRENT_USER WITH INHERIT TRUE, SET TRUE;
ALTER ROLE app_migrator CREATEDB;
\endif

\ir ../postgres/grants.sql

\if :is_super
\else
ALTER ROLE app_migrator NOCREATEDB;
REVOKE app_migrator FROM CURRENT_USER;
\endif

-- end-state assertion: any deviation raises and rolls the whole transaction back.
DO $$
DECLARE
  app_roles text[] := ARRAY['app_migrator', 'app_api', 'app_worker', 'gate_owner',
    'identity_owner', 'audit_owner', 'purge_owner', 'admin_owner', 'limiter_owner'];
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ANY (app_roles)
             AND (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole OR rolreplication)) THEN
    RAISE EXCEPTION 'bootstrap end state: an application role has a forbidden attribute';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ANY (app_roles) AND rolcanlogin
             AND rolname NOT IN ('app_migrator', 'app_api', 'app_worker')) THEN
    RAISE EXCEPTION 'bootstrap end state: an owner role can log in';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member
             WHERE r.rolname IN ('app_api', 'app_worker')) THEN
    RAISE EXCEPTION 'bootstrap end state: app_api/app_worker are members of a role';
  END IF;
  -- Covers createrole_self_grant too: the admin must hold neither the privileges (USAGE =
  -- INHERIT) nor SET of ANY application role; only PG16's implicit ADMIN-only grant remains.
  IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)
     AND EXISTS (SELECT 1 FROM unnest(app_roles) AS r(name)
                 WHERE pg_has_role(current_user, r.name, 'USAGE')
                    OR pg_has_role(current_user, r.name, 'SET')) THEN
    RAISE EXCEPTION 'bootstrap end state: the admin holds privileges or SET of an application role';
  END IF;
  IF (SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database())
     <> 'app_migrator' THEN
    RAISE EXCEPTION 'bootstrap end state: app_migrator does not own the database';
  END IF;
  IF has_database_privilege('public', current_database(), 'TEMPORARY') THEN
    RAISE EXCEPTION 'bootstrap end state: PUBLIC still has TEMPORARY';
  END IF;
END
$$;

COMMIT;

-- Post-check (read-only, for the record).
SELECT r.rolname, r.rolcanlogin, r.rolsuper, r.rolbypassrls, r.rolcreatedb, r.rolcreaterole
FROM pg_roles r
WHERE r.rolname IN ('app_migrator', 'app_api', 'app_worker', 'gate_owner', 'identity_owner',
                    'audit_owner', 'purge_owner', 'admin_owner', 'limiter_owner')
ORDER BY r.rolname;
\echo 'bootstrap: roles created WITHOUT passwords. Step 6, in an interactive psql as the admin:'
\echo '  SET password_encryption = ''scram-sha-256'';'
\echo '  \\password app_migrator     -- then \\password app_api and \\password app_worker'
\echo '  Three different generated values, at least 24 characters each (checklist C4).'
\echo 'Then run the release step (alembic upgrade head as app_migrator).'
