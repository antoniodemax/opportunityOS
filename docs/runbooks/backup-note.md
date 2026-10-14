# BACKUP NOTE (ROADMAP Phase 1 exit 11 [L])

Date: 2026-10-14. Budget $0 (D-003). Recovery objectives (RPO <= 24 h, RTO <= 4 h) are OPEN
(D-010, Q-4).

## What backup exists today
- **Local:** none. The only copy of local data is the Docker volume `opportunity-os_db-data`.
  No scheduled `pg_dump`, no off-machine copy. `docker compose down -v`, a disk failure or a
  volume prune loses everything. Local data is synthetic only, so this is accepted for Phase 1.
- **Deletion ledger (local):** the worker writes it to `/tmp/opportunity-os/deletion-ledger.jsonl`
  INSIDE the worker container when `DELETION_LEDGER_PATH` is unset (development default). It is
  lost whenever the worker container is recreated. Locally the ledger is therefore not durable.
- **Staging:** does not exist (B-01/B-02). Free tiers may offer no backups or short retention
  (unverified); whatever the chosen provider gives must be read and recorded at B-01.
- **Production:** does not exist; backups are [B$] BLOCKED-ON-BUDGET.

## Restore status: UNPROVEN
No restore has ever been performed or timed. The restore drill (restore + deletion-ledger replay
+ measured RPO/RTO) is a **Phase 5** exit item (ROADMAP Phase 5 exit 1, NFR-REL-2), not Phase 1.

## Manual local dump (optional, owner's choice; contains whatever is in the dev DB)
Write dumps to an explicit directory OUTSIDE the repository (`*.dump` is also in `.gitignore`
as a safety net):
```bash
mkdir -p ~/oos-backups && chmod 700 ~/oos-backups
docker compose exec -T db pg_dump -U postgres -d opportunity -Fc > ~/oos-backups/opportunity-$(date +%F).dump
# restore into a SCRATCH database only, never over the shared one:
docker compose exec -T db createdb -U postgres -O app_migrator opportunity_restore_check
docker compose exec -T db pg_restore -U postgres -d opportunity_restore_check --no-owner \
  --role=app_migrator < ~/oos-backups/opportunity-YYYY-MM-DD.dump
```
NOT RUN by this task. Dump files contain personal data if the database does.

**This restore check does NOT reproduce the security model.** `--no-owner --role=app_migrator`
makes `app_migrator` own every object, including the SECURITY DEFINER functions that must be
owned by the NOLOGIN owner roles (`gate_owner`, `identity_owner`, ...), so definer privileges,
RLS behaviour and the privilege-matrix guarantees differ from a migrated database; database-level
settings from `infra/postgres/grants.sql` are also not in the dump and must be re-applied
(`psql -v ON_ERROR_STOP=1 -d opportunity_restore_check -f infra/postgres/grants.sql` as a
superuser). A faithful restore keeps ownership (restore as a superuser without `--no-owner`
into a cluster where the roles exist) and is verified with the catalog/privilege-matrix tests:
that is part of the Phase 5 drill, not done here.

## After any restore (mandatory order)
1. Keep api and worker stopped. 2. Run the deletion ledger replay (`owner-cli.md`,
`deletion replay-ledger`) so users deleted after the backup are deleted again. 3. Rotate
`K_GATE_CURRENT` if `gate_keys` came back older than the running key. 4. Start api and worker.
