# Local Postgres bootstrap (P1-T02, grants split out in P1-T03)

LOCAL DEVELOPMENT / CI ONLY. Production and staging roles are created by the owner through the
bootstrap doc (P1-T29); nothing in this directory is run against a managed database.

## What runs, and when

`compose.yaml` mounts `init-roles.sql` into `/docker-entrypoint-initdb.d/` of the official
`postgres` image. The image runs it exactly once, when the `db-data` volume is empty, as the
`postgres` superuser connected to `POSTGRES_DB` (`opportunity`), with `ON_ERROR_STOP=1`.
To re-run it: `docker compose down -v` (deletes all local data) and bring the stack up again.

`init-roles.sql` (role creation) and `grants.sql` (everything else, idempotent) together:
- reads the role passwords from the container environment with psql `\getenv`
  (`APP_MIGRATOR_DB_PASSWORD`, `APP_API_DB_PASSWORD`, `APP_WORKER_DB_PASSWORD`) and aborts the
  init if any is unset or empty;
- creates login roles `app_migrator`, `app_api`, `app_worker` (none superuser, none BYPASSRLS,
  none can create roles or databases);
- creates NOLOGIN owner roles `gate_owner`, `identity_owner`, `audit_owner`, `purge_owner`,
  `admin_owner`, `limiter_owner` (DATABASE_SCHEMA section 2.1); `app_api`/`app_worker` are not
  members of them;
- (grants.sql) makes `app_migrator` the owner of the `opportunity` database;
- `REVOKE TEMPORARY ON DATABASE opportunity FROM PUBLIC` and `FROM app_migrator` (the owner's
  implicit TEMP; as owner it could re-grant itself, so this is hygiene, not a boundary), `REVOKE CREATE ON SCHEMA public FROM PUBLIC`,
  `ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator REVOKE TRUNCATE ON TABLES FROM PUBLIC, app_api, app_worker`;
- sets per-role `lock_timeout`, `idle_in_transaction_session_timeout`, `statement_timeout`
  (DATABASE_SCHEMA 2.1, D-009 proposed values);
- pins `log_parameter_max_length_on_error = 0` per role for `app_api` and `app_worker`
  (`ALTER ROLE ... SET`), because that parameter is user-settable (see below).

Since P1-T03 `init-roles.sql` only CREATES the roles (with passwords). Everything else is in
`grants.sql`, mounted as `20-grants.sql` so it runs right after: plain, idempotent SQL relative to
`current_database()` that the owner also runs on the managed host (P1-T29:
`psql -v ON_ERROR_STOP=1 -d <db> -f grants.sql` as the provider's admin role) and that the test
harness applies to every scratch database. Table and function grants are NOT in either file; they
arrive with migrations (`backend/migrations/helpers.py`).

### Decision (P1-T03): app_migrator and the owner roles

`ALTER FUNCTION ... OWNER TO <role>` requires the caller to be able to `SET ROLE <role>` and the
new owner to hold `CREATE` on the function's schema (verified on 17.11: without membership the
statement fails with `must be able to SET ROLE "<role>"`). Options were (a) membership, (b) doing
it as superuser (not available to the migrate step, and not on a managed host), (c) `SET ROLE`
inside migrations (also needs membership). Chosen: (a) with the narrowest PostgreSQL 16+ options,
`GRANT <six owner roles> TO app_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE`:
- SET lets `harden_definer_function` move ownership and `as_owner` replace an owner's function;
- INHERIT FALSE: app_migrator gains none of the owner roles' privileges or RLS policies implicitly;
- ADMIN FALSE: it cannot grant the roles to anyone (`app_api`/`app_worker` stay members of no role).
The owner role gets `CREATE` on the schema only for the duration of the ownership change, inside
the migration transaction (`GRANT CREATE ... ; ALTER ... OWNER ...; REVOKE CREATE ...`).
Residual: app_migrator (an owner-only credential that already owns every table) can act as any
owner role; this adds no capability to the runtime roles. Catalog tests assert the exact options
(`tests/migrations/test_bootstrap_catalog.py`).

The passwords in `.env.example` (`localdev`) are documented, non-secret local placeholders.

## Server logging (security review requirement)

The `db` service (image `postgres:17.11-bookworm`, pinned by digest in `compose.yaml`) starts
Postgres with:

| Setting | Value | Why |
|---|---|---|
| `log_statement` | `none` | no statement text |
| `log_duration` | `off` | |
| `log_min_duration_statement`, `log_min_duration_sample` | `-1` | no slow-query lines |
| `log_parameter_max_length` | `0` | no bind values on any logged statement |
| `log_parameter_max_length_on_error` | `0` | no bind values in error CONTEXT lines |
| `log_error_verbosity` | `terse` | drops DETAIL/HINT/QUERY/CONTEXT (a unique or CHECK violation DETAIL quotes row values) |
| `log_min_error_statement` | `panic` | the text of a failing statement is not logged |

Check with:

```bash
docker compose exec -T db psql -U postgres -d opportunity -Atc "SHOW log_parameter_max_length" -c "SHOW log_parameter_max_length_on_error" -c "SHOW log_statement" -c "SHOW log_error_verbosity" -c "SHOW log_min_error_statement"
```

`log_parameter_max_length`, `log_statement`, `log_error_verbosity` and `log_min_error_statement`
are superuser-context; `log_parameter_max_length_on_error` is user-settable, so it is also pinned
per role (`pg_db_role_setting`) and the pools `RESET ALL` on check-in (P1-T03, SEC-DB-27).

Residual: the PRIMARY error message can still quote input, for example
`invalid input syntax for type uuid: "<value>"` or `invalid input syntax for type integer: "<value>"`.
The application therefore validates types (Pydantic) before any value reaches SQL. The managed
host must use the same values (P1-T29 checklist).

## Connecting from the host

Port `127.0.0.1:55432` only (never `0.0.0.0`):

```bash
psql "postgresql://postgres:localdev@127.0.0.1:55432/opportunity"
```
