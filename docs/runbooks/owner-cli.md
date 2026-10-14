# Owner CLI operations

All admin writes are CLI-only until admin TOTP exists (D-012/D8; admin HTTP routes are refused
in staging/production). The CLI runs as `app_migrator` from the OWNER'S INTERACTIVE SHELL
only: `APP_ENV` unset (or `development`/`test` locally), `MIGRATOR_DATABASE_URL` set,
`DATABASE_URL` unset. The admin subcommands refuse otherwise: `APP_ENV` outside
`OWNER_APP_ENVS` (`backend/app/cli_admin.py`; `staging`/`production` are refused), a set
`DATABASE_URL`, or a migrator URL whose user is not `app_migrator`. The `cli.py` database
commands (`gate-key`, `create-invite`, `create-admin`) refuse the same `APP_ENV` values in code
(`OWNER_APP_ENVS`) and turn any database refusal into exit 2 with the driver error class only
(`create-admin` on an existing email: "an account with this email already exists"); they also
refuse a set `DATABASE_URL`, like the admin subcommands. `seal-keygen` touches no
database and is not checked; `ingest-fixtures` keeps its development/test-only rule. Never run any of them as a platform release command, a
CI step or another non-interactive job: `gate-key rotate`, `seal-keygen` and `create-invite`
print secrets once, which would land in logs. Code:
`backend/app/cli.py`, `backend/app/cli_admin.py`; reference: `backend/README.md` "Owner CLI".

## How to run it
- Local, through Compose (the `migrate` service already has only the migrator URL):
  `docker compose run --rm migrate python -m app.cli <command>` (interactive TTY, so the
  confirmation prompt works; add `--yes` only in scripts). This form was used for
  `gate-key rotate` in the T09/T10 smoke (docs/PROGRESS.md).
- Local, from the host: `cd backend && env -u APP_ENV -u DATABASE_URL MIGRATOR_DATABASE_URL=postgresql+psycopg://app_migrator:localdev@127.0.0.1:55432/opportunity uv run python -m app.cli <command>`
  (local placeholder password; never put the migrator URL in `.env` read by the api).
- Staging: the owner's machine, one interactive shell with the `[owner-cli]` variables of
  `infra/staging/env.staging.example` (no `APP_ENV`): `unset APP_ENV DATABASE_URL`, then
  `read -rs MIGRATOR_DATABASE_URL && export MIGRATOR_DATABASE_URL` (likewise
  `LIMITER_PEPPER` for invites), then the command; `unset` them afterwards [B-01/B-02].
  NOT RUN (no staging).

## Exit codes
| Code | Meaning |
|---|---|
| 0 | done. Writes and the audited reads (`source status`, `queue list`, `report list`) print `audit event: <id>` |
| 2 | refused, nothing changed (bad input, wrong `APP_ENV`/`DATABASE_URL`, not confirmed, wrong state, database refusal; the message names the reason, never the URL or a secret). Also argparse usage errors |
| 1 | admin subcommands: only `deletion replay-ledger`, meaning finished but some entries NOT applied (`busy`: a job of that user was running, stop the worker and replay again; `mismatch`: the entry's request id names another principal, investigate the ledger). Any command: an unexpected error (Python traceback; `cli.py` commands only catch their own refusals). Treat as FAILED with unknown outcome and check the `system` audit chain before retrying |
| 3 | `deletion replay-ledger` only: stopped by an error, PARTIALLY APPLIED (printed counts + `admin.deletion_ledger_replayed` event); fix the cause and run again (idempotent) |

`--reason` is always a code matching `^[a-z][a-z0-9_]{0,63}$`, never free text. Each write
appends one event to the `system` audit chain (`audit_append_cli`, actor `admin`).

## Operations
| Situation | Command | Notes |
|---|---|---|
| Source health (read-only, audited) | `python -m app.cli source status` | health and newest run per source |
| Queue inspection (read-only, audited) | `python -m app.cli queue list [--status dead\|queued\|running] [--limit 1..500]` | default `dead`; never shows payload, dedupe key or sealed secret |
| Takedown of a job (legal/abuse) | `python -m app.cli job takedown --job <JOB_ID> --reason <code>` | tombstone; delete or scrub+hide |
| Source kill switch | `python -m app.cli source disable --source jobicy --reason kill_switch` | jobs of a disabled source are hidden |
| Re-enable a source | `python -m app.cli source enable --source jobicy --reason <code>` | REFUSED while the register entry is pending; Jobicy stays pending until D-001/B-03 |
| Change source hosts | `source edit --source K --allowed-hosts H,.. [--listing-hosts H,..]`, then the same with `--confirm TOKEN` within 5 min | applying disables the source and resets the owner decision to pending |
| Report triage | `python -m app.cli report list [--status open] [--limit 50]`, then `report resolve --report <ID> --status resolved\|dismissed --reason <code>` | list shows no reporter identity; no free-text note (D-017 d) |
| Queue dead-letter retry | `python -m app.cli queue retry --job <JOB_ID>` | only `dead` jobs; refused if a live job has the same dedupe key; a sealed email secret is NOT restored, so a retried `send_email` cannot deliver its token: ask the user to request a new email |
| Suspend / unsuspend | `python -m app.cli user suspend\|unsuspend --email <E>` | suspend revokes sessions |
| Force logout | `python -m app.cli user revoke-sessions --email <E>` | |
| Cancel a deletion | `python -m app.cli deletion cancel --request <REQUEST_ID>` | only while `queued` (also after the grace period while the purge waits); account active again |
| Ledger replay after a restore | stop api+worker, then `python -m app.cli deletion replay-ledger --file <PATH>` | validates the whole file first, shows entries and principals still present, asks to confirm; exit 1/3 as above |
| Invite a user | `python -m app.cli create-invite [--email E] [--days 1..30]` | needs `LIMITER_PEPPER` = the API's pepper; code shown once |
| Create the admin | `ADMIN_EMAIL_ALLOWLIST=<email> python -m app.cli create-admin --email <E>` | password prompted twice |

Ledger file location: local default inside the worker container
(`/tmp/opportunity-os/deletion-ledger.jsonl`; copy it out with
`docker compose cp worker:/tmp/opportunity-os/deletion-ledger.jsonl <host path>` and use the
host-side CLI form); staging `DELETION_LEDGER_PATH` on storage not restored with the database.

## Key rotation
### Gate key (`K_GATE_CURRENT`, API only)
`gate_keys` accepts at most two unretired keys; the API holds only the current one (the code has
no `K_GATE_PREVIOUS` setting; the database verifies proofs against any unretired key).
1. `python -m app.cli gate-key rotate` prints `K_GATE_CURRENT=<id>:<hex>` once (refused, exit 2,
   if two unretired keys already exist: retire the older first).
2. Put the new value in the API environment (local: `.env`, then
   `docker compose up -d --wait api`; staging: API secret store + redeploy).
3. Wait at least 120 s after the API runs the new key, then
   `python -m app.cli gate-key retire --key-id <old id>`.
4. Suspected compromise: retire the old key immediately after the new API is up (in-flight
   proofs fail closed; users retry).
Gap: DATABASE_SCHEMA 6.4 says retired rows are deleted by the CLI after 7 days; no such
command exists yet.

### Email sealing key pair (`EMAIL_SEAL_PUBLIC_KEY` API, `EMAIL_SEAL_PRIVATE_KEY` worker)
The worker holds ONE private key (`EMAIL_SEAL_PRIVATE_KEY_PREVIOUS` from DATABASE_SCHEMA 6.1 is
not implemented), so rotation drains first:
1. `python -m app.cli seal-keygen` (prints the pair once; no database access).
2. Set the new PUBLIC key on the API and redeploy/recreate the API (new emails are sealed with it).
3. Let the worker drain: as `app_migrator`,
   `SELECT count(*) FROM public.background_jobs WHERE type = 'send_email' AND status IN ('queued','running');`
   until 0 (local: `docker compose exec -T worker python -m app.worker --once` forces a round).
4. Set the new PRIVATE key on the worker and recreate it.
Rows sealed with the old key that are still queued at step 4 fail and go `dead`; the user
requests a new email. Compromise: do steps 1, 2, 4 at once and accept those failures.

### Other secrets
`CSRF_HMAC_SECRET` (invalidates every current CSRF token; clients must fetch a new one),
`LIMITER_PEPPER` (resets rate-limit buckets and invalidates unconsumed invites), SMTP credential
(provider console, worker store). Role passwords: in an interactive psql as the provider admin
(connection via `PG*` variables and `read -rs PGPASSWORD`), `SET password_encryption =
'scram-sha-256';` then `\password <role>`, which sends only a client-computed SCRAM verifier
(never `ALTER ROLE ... PASSWORD '<plaintext>'`); then update the secret stores and redeploy.
Local dev values are placeholders and need no rotation.
