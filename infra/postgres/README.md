# Local Postgres bootstrap (P1-T02)

LOCAL DEVELOPMENT / CI ONLY. Production and staging roles are created by the owner through the
bootstrap doc (P1-T29); nothing in this directory is run against a managed database.

## What runs, and when

`compose.yaml` mounts `init-roles.sql` into `/docker-entrypoint-initdb.d/` of the official
`postgres` image. The image runs it exactly once, when the `db-data` volume is empty, as the
`postgres` superuser connected to `POSTGRES_DB` (`opportunity`), with `ON_ERROR_STOP=1`.
To re-run it: `docker compose down -v` (deletes all local data) and bring the stack up again.

`init-roles.sql`:
- reads the role passwords from the container environment with psql `\getenv`
  (`APP_MIGRATOR_DB_PASSWORD`, `APP_API_DB_PASSWORD`, `APP_WORKER_DB_PASSWORD`) and aborts the
  init if any is unset or empty;
- creates login roles `app_migrator`, `app_api`, `app_worker` (none superuser, none BYPASSRLS,
  none can create roles or databases);
- creates NOLOGIN owner roles `gate_owner`, `identity_owner`, `audit_owner`, `purge_owner`,
  `admin_owner`, `limiter_owner` (DATABASE_SCHEMA section 2.1); `app_api`/`app_worker` are not
  members of them;
- makes `app_migrator` the owner of the `opportunity` database;
- `REVOKE TEMPORARY ON DATABASE opportunity FROM PUBLIC` and `FROM app_migrator` (the owner's
  implicit TEMP; as owner it could re-grant itself, so this is hygiene, not a boundary), `REVOKE CREATE ON SCHEMA public FROM PUBLIC`,
  `ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator REVOKE TRUNCATE ON TABLES FROM PUBLIC, app_api, app_worker`;
- sets per-role `lock_timeout`, `idle_in_transaction_session_timeout`, `statement_timeout`
  (DATABASE_SCHEMA 2.1, D-009 proposed values);
- pins `log_parameter_max_length_on_error = 0` per role for `app_api` and `app_worker`
  (`ALTER ROLE ... SET`), because that parameter is user-settable (see below).

Table and function grants are NOT made here; they arrive with migrations (P1-T03 onward,
`infra/postgres/grants.sql`, `backend/migrations/helpers.py`). Membership of `app_migrator` in
owner roles (needed to `ALTER FUNCTION ... OWNER TO <owner>`) is a P1-T03 decision.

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
