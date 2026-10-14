#!/usr/bin/env bash
# B-05 pooler check (P1-T29 item 5; ADR 0004, ADR 0007 M1.1). PREPARED ONLY.
#
# Proves, against the managed host's CONNECTION POOLER, the properties the RLS design relies on:
#   1. set_config('app.user_id', v, true) is visible inside its own transaction and gone after
#      COMMIT (transaction-local context; DATABASE_SCHEMA 2.2).
#   2. That value never appears in a LATER client connection (no cross-client leak), over N
#      rounds. A leak is a hard FAIL: RLS would see another user's id.
#   3. Session-level SET leakage across clients is REPORTED (info): transaction pooling leaks it
#      by design; the app never uses session SET and its pools RESET ALL on check-in
#      (SEC-DB-27), so this is informational, but it must be known.
#   4. The per-role settings from infra/postgres/grants.sql reach sessions opened through the
#      pooler (statement_timeout, lock_timeout, idle_in_transaction_session_timeout,
#      log_parameter_max_length_on_error). A pooler that logs in as a different user would
#      silently drop them: FAIL.
#
# Connection: ONLY libpq environment variables, so no URL or password appears in argv, `ps`
# output or shell history (owner machine, after B-01/B-02; requires psql):
#   export PGHOST=<pooler host> PGPORT=<pooler port> PGDATABASE=<app db> PGUSER=app_api \
#          PGSSLMODE=require
#   read -rs PGPASSWORD && export PGPASSWORD      # or PGPASSFILE=<0600 file>
#   infra/staging/pooler-check.sh [ROUNDS]          # default 20 rounds
#   unset PGPASSWORD
#
# Exit codes: 0 pass; 1 a check FAILED; 2 usage/environment error; 3 psql failed (cannot
# connect, query error): the run proves nothing. Missing or malformed results count as FAIL.
# Rehearsed against a direct (no pooler) scratch connection only; the real B-05 run is NOT RUN
# until a host exists.
set -uo pipefail

usage() { echo "pooler-check: $*" >&2; exit 2; }
for v in PGHOST PGDATABASE PGUSER PGSSLMODE; do
  [[ -n "${!v:-}" ]] || usage "$v is not set (libpq environment; see the header)"
done
[[ -n "${PGPASSWORD:-}" || -n "${PGPASSFILE:-}" ]] || usage "set PGPASSWORD (read -rs) or PGPASSFILE (mode 0600)"
for v in DATABASE_URL PGSERVICE; do
  [[ -z "${!v:-}" ]] || usage "$v must not be set (connection comes from PG* variables only)"
done
case "$PGSSLMODE" in require|verify-ca|verify-full|disable) ;; *) usage "PGSSLMODE must be require, verify-ca or verify-full";; esac
[[ "$PGSSLMODE" != "disable" || "${POOLER_CHECK_ALLOW_PLAINTEXT:-}" == "local-rehearsal" ]] \
  || usage "PGSSLMODE=disable is only for the local rehearsal"
rounds="${1:-20}"
[[ "$rounds" =~ ^[0-9]+$ ]] && (( rounds >= 2 )) || usage "ROUNDS must be an integer >= 2"
command -v psql >/dev/null || usage "psql not found"

errlog=$(mktemp)
trap 'rm -f "$errlog"' EXIT
# Run psql; on failure report and exit 3 (distinct from usage and from a failed check).
q() {
  local out
  if ! out=$(psql -X -A -t -q -v ON_ERROR_STOP=1 "$@" 2>"$errlog"); then
    echo "ERROR psql failed: $(head -c 300 "$errlog" | tr '\n' ' ')" >&2
    echo "pooler-check: psql failed; nothing was proven (exit 3)" >&2
    exit 3
  fi
  printf '%s\n' "$out"
}
fail=0
probe="00000000-0000-4000-8000-0000000000b5"
uuid_re='^[0-9a-f-]{36}$'

# 1. transaction-local visibility
out1=$(q <<SQL
BEGIN;
SELECT set_config('app.user_id', '$probe', true);
SELECT current_setting('app.user_id', true);
COMMIT;
SELECT 'after:' || coalesce(current_setting('app.user_id', true), '');
SQL
) || exit 3
mapfile -t lines <<<"$out1"
if [[ ${#lines[@]} -eq 3 && "${lines[1]}" == "$probe" && "${lines[2]}" == "after:" ]]; then
  echo "PASS 1 transaction-local app.user_id visible in-transaction and cleared after COMMIT"
else
  echo "FAIL 1 transaction-local app.user_id (expected 3 result lines: probe, probe, 'after:'; got ${#lines[@]})"
  fail=1
fi

# 2. no cross-client leak of the transaction-local value; 3. session SET leak (info)
leaks=0; session_leaks=0; malformed=0; pids=()
for ((i = 1; i <= rounds; i++)); do
  value="00000000-0000-4000-8000-$(printf '%012d' "$i")"
  set_out=$(q -c "BEGIN" -c "SELECT set_config('app.user_id', '$value', true)" -c "COMMIT") || exit 3
  [[ "$set_out" == "$value" ]] || malformed=$((malformed + 1))
  q -c "SET app.pooler_probe = 'session-$i'" >/dev/null || exit 3
  seen_out=$(q -c "SELECT 'u:' || coalesce(current_setting('app.user_id', true), '')" \
    -c "SELECT 's:' || coalesce(current_setting('app.pooler_probe', true), '')" \
    -c "SELECT pg_backend_pid()") || exit 3
  mapfile -t seen <<<"$seen_out"
  if [[ ${#seen[@]} -ne 3 || "${seen[0]}" != u:* || "${seen[1]}" != s:* || ! "${seen[2]}" =~ ^[0-9]+$ ]]; then
    malformed=$((malformed + 1)); continue
  fi
  [[ "${seen[0]}" != "u:" ]] && leaks=$((leaks + 1))
  [[ "${seen[1]}" != "s:" ]] && session_leaks=$((session_leaks + 1))
  pids+=("${seen[2]}")
done
distinct=$(printf '%s\n' "${pids[@]:-}" | sort -u | grep -c . || true)
if (( leaks == 0 && malformed == 0 )); then
  echo "PASS 2 no app.user_id leak into a later client over $rounds rounds"
else
  echo "FAIL 2 app.user_id leaked in $leaks round(s), malformed results in $malformed round(s), of $rounds"
  fail=1
fi
echo "INFO 3 session-level SET seen by a later client in $session_leaks of $rounds rounds;" \
  "$distinct distinct server backends for $rounds clients (fewer = pooled backends reused)"

# 4. per-role settings through the pooler
out4=$(q -c "SELECT current_user" -c "SHOW statement_timeout" -c "SHOW lock_timeout" \
  -c "SHOW idle_in_transaction_session_timeout" -c "SHOW log_parameter_max_length_on_error") || exit 3
mapfile -t s <<<"$out4"
if [[ ${#s[@]} -eq 5 && "${s[0]}" == "app_api" && "${s[1]}" == "15s" && "${s[2]}" == "3s" \
      && "${s[3]}" == "30s" && "${s[4]}" == "0" ]]; then
  echo "PASS 4 role settings apply through the pooler (current_user=app_api, 15s/3s/30s, log_parameter_max_length_on_error=0)"
else
  echo "FAIL 4 role settings through the pooler: user=${s[0]:-?} statement_timeout=${s[1]:-?}" \
    "lock_timeout=${s[2]:-?} idle_in_tx=${s[3]:-?} log_parameter_max_length_on_error=${s[4]:-?}"
  fail=1
fi

if (( fail )); then
  echo "pooler-check: FAILED (record in docs/PROGRESS.md under B-05; ADR 0004 stays Proposed for this host)"
  exit 1
fi
echo "pooler-check: passed. Record the output, host, pooler mode and date under B-05."
