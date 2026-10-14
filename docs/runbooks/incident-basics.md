# Incident basics (Phase 1)

The OWNER decides and communicates; agents contain, collect facts and draft. No external
notification (ODPC, users, providers) is sent by an agent. Phase 1 holds synthetic data only
(D-005); a full breach-response runbook and a tested reporting path are launch blockers
(SECURITY B5-5, NFR-OPS-5).

## 1. Key or credential compromise
1. Tell the owner. Write down what leaked, where (commit, log, chat, CI artifact), since when.
2. Contain by rotating (`owner-cli.md` "Key rotation"); order by blast radius:
   - `MIGRATOR_DATABASE_URL` / role passwords: new password with psql `\password <role>` as
     the provider admin (client-side SCRAM; never a plaintext `ALTER ROLE ... PASSWORD`),
     update stores, redeploy; review the `system` audit chain for CLI events you did not run.
   - `K_GATE_CURRENT`: rotate and retire the old key immediately.
   - `EMAIL_SEAL_PRIVATE_KEY`: new pair at once; queued sealed emails become undeliverable.
   - `CSRF_HMAC_SECRET`, `LIMITER_PEPPER`, `TRUSTED_PROXY_SECRET`, SMTP credential: replace.
   - Revoke sessions of affected users: `user revoke-sessions --email E`.
   All owner CLI steps run from the owner's interactive shell only (`APP_ENV` unset,
   `MIGRATOR_DATABASE_URL` set, `DATABASE_URL` unset; `owner-cli.md`), never from CI or a
   release job.
3. A secret committed to git is compromised even after deletion: rotate first, then decide with
   the owner about history rewriting (force-push needs owner authorization). Never add a
   `.gitleaksignore` entry for a real secret.
4. Record the incident and actions in `docs/PROGRESS.md` (no secret values).

## 2. Data exposure (personal data seen by someone who should not)
1. Stop the exposure: source kill switch, `job takedown`, suspend the account, or stop the
   API (`docker compose stop api`; on staging scale to zero) as appropriate.
2. Preserve evidence without copying more personal data: time window, affected tables/users by
   id, the audit chain events. Do not paste personal data into issues or chat.
3. Owner decides on notification. Kenya Data Protection Act obligations are UNRESOLVED:
   U-5 (breach notification: the ODPC breach form asks whether the report came after 72 hours
   of discovery; the statutory wording was not read), U-1 (controller/processor status),
   U-2 (ODPC registration), U-3 (cross-border transfer), U-7 (data subject rights), U-8/U-9
   (operational and pseudonymous data). See SECURITY.md section on Kenya DPA; D-005, B-09.
   Until resolved: treat any real-person exposure as reportable and let the owner decide with
   advice; no real-user data may be on local or staging in the first place.
4. If the exposure involves a provider (host, database, email), the owner contacts it.

## 3. Ingestion / source problems
Source misbehaving or terms in doubt: `source disable --source jobicy --reason kill_switch`.
Live Jobicy ingestion is not authorized at all (D-001, B-03).

## 4. Service down (local)
`docker compose ps`, `docker compose logs --tail 100 api worker db` (logs never contain
secrets or bodies by design), `/healthz`, `/readyz` (503 = database unreachable or migration
head mismatch). Never `down -v` to "fix" a shared stack.
