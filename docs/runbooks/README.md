# Runbooks

Operational procedures for Opportunity OS. Phase 1 scope: the local Docker Compose stack plus
PREPARED (not provisioned) staging. Where a step was actually executed, the date and result are
stated; everything else is marked NOT RUN or BLOCKED with the owner decision ID
(`docs/DECISIONS.md`).

This directory replaces the single `docs/RUNBOOK.md` named in IMPLEMENTATION_PLAN P1-T30.

| Runbook | Covers |
|---|---|
| [local-deploy-and-rollback.md](local-deploy-and-rollback.md) | start, rebuild, redeploy and roll back the local stack; reset; rehearsal status |
| [migrations.md](migrations.md) | migration policy: new revisions only, freeze test, lint, downgrade rules |
| [backup-note.md](backup-note.md) | BACKUP NOTE (ROADMAP Phase 1 exit 11): what backup exists at $0; restore UNPROVEN |
| [owner-cli.md](owner-cli.md) | owner CLI operations with exact commands and exit codes |
| [incident-basics.md](incident-basics.md) | key compromise, data exposure, who decides, Kenya DPA open items |
| [`infra/staging/`](../../infra/staging/README.md) | staging config, deploy, rollback, checklist (prepared only; B-01/B-02/B-04) |

Rules that apply to every runbook: never `docker compose down -v` on a stack someone else is
using (it deletes the database volume); never paste secrets into docs, issues or chat; the
migrator credential never enters the API/worker environment; real-user data never enters
local or staging (D-005).
