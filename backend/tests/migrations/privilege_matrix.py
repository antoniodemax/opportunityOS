"""Privilege-matrix catalog check (SEC-DB-09 skeleton; P1-T06 acceptance 9).

DATABASE_SCHEMA 2.1 (privilege matrix) and 2.4 (definer list) are the single source of truth.
This module mirrors them as data and diffs the live catalog against it. It GROWS WITH EVERY
TABLE TASK: a migration that adds a relation, a grant, a column grant or a SECURITY DEFINER
function fails ``test_privilege_matrix`` until the entry is added here, in the same PR, matching
the documented matrix (P1-T07 audit/queue, P1-T08 sources/jobs, P1-T09/T10 identity, ...).

Scope of each check:
- every relation in schemas ``public`` and ``ext`` (tables, views, sequences, ...) is listed;
- table-level privileges of PUBLIC, ``app_api``, ``app_worker`` and every owner role equal the
  listed set exactly (owner roles: DATABASE_SCHEMA 2.1 "Owner roles" table, for the relations
  that exist so far);
- column-level privileges of those grantees equal the listed set exactly;
- every SECURITY DEFINER function is listed with its owner and EXACT EXECUTE grantees
  (PUBLIC never).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import Connection, text

OWNER_ROLES = (
    "gate_owner",
    "identity_owner",
    "audit_owner",
    "purge_owner",
    "admin_owner",
    "limiter_owner",
)
GRANTEES = ("PUBLIC", "app_api", "app_worker", *OWNER_ROLES)
SCHEMAS = ("public", "ext")

TablePrivileges = Mapping[str, frozenset[str]]  # grantee -> privileges
ColumnPrivileges = Mapping[str, frozenset[tuple[str, str]]]  # grantee -> {(privilege, column)}

# --- The matrix (DATABASE_SCHEMA 2.1). Unlisted grantees hold nothing. -------------------------

EXPECTED_TABLES: dict[str, TablePrivileges] = {
    # 0001_baseline: /readyz compares the revision (EP-OPS-02).
    "public.alembic_version": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT"}),
    },
    # 0002_audit_queue (P1-T07; DATABASE_SCHEMA 2.1, 6.1, 6.2)
    "public.background_jobs": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT"}),
        "purge_owner": frozenset({"DELETE"}),  # retention_purge (terminal rows past 30 days)
    },
    "public.audit_events": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT"}),
        "audit_owner": frozenset({"INSERT", "SELECT"}),
    },
    "public.audit_chain_heads": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT"}),
        "audit_owner": frozenset({"INSERT", "SELECT", "UPDATE"}),
    },
    "public.audit_principals": {
        "audit_owner": frozenset({"INSERT", "SELECT"}),
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    "public.auth_failure_events": {
        # app_api: column INSERT only (EXPECTED_COLUMNS); occurred_at is the DB default
        "app_worker": frozenset({"SELECT"}),  # no DELETE: retention_purge only (M-3)
        "purge_owner": frozenset({"DELETE"}),
    },
    # 0003_identity (P1-T09/T10; DATABASE_SCHEMA 2.1, 3, 6.4). Column grants in EXPECTED_COLUMNS.
    "public.users": {
        "identity_owner": frozenset({"SELECT", "INSERT", "UPDATE"}),
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    "public.sessions": {
        "identity_owner": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    "public.one_time_tokens": {
        "identity_owner": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    "public.policy_documents": {
        "app_api": frozenset({"SELECT"}),
        "identity_owner": frozenset({"SELECT"}),
    },
    "public.policy_acceptances": {
        "app_api": frozenset({"SELECT", "INSERT"}),
        "identity_owner": frozenset({"INSERT"}),
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    "public.registration_invites": {
        "identity_owner": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
        # 0009_rg5_fixes: users_scrub_invites (AFTER DELETE on users) runs as purge_owner
        "purge_owner": frozenset({"DELETE"}),
    },
    "public.system_settings": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT"}),
        "identity_owner": frozenset({"SELECT"}),
        "purge_owner": frozenset({"SELECT"}),
    },
    "public.gate_keys": {"gate_owner": frozenset({"SELECT"})},  # SEC-DB-15: no app role
    "public.rate_limit_buckets": {  # SEC-DB-18: no app-role privilege at all
        "limiter_owner": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
    },
    # 0004_profile (P1-T12; DATABASE_SCHEMA 2.1 "profiles, profile_*" row; purge_owner: SELECT
    # and DELETE on every U/C table for delete_user, P1-T21).
    **{
        f"public.{table}": {
            "app_api": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
            "app_worker": frozenset({"SELECT"}),
            "purge_owner": frozenset({"SELECT", "DELETE"}),
        }
        for table in (
            "profiles",
            "profile_skills",
            "profile_experiences",
            "profile_educations",
            "profile_projects",
            "profile_credentials",
            "profile_links",
        )
    },
    # 0005_sources_jobs (P1-T17/T19/T20; DATABASE_SCHEMA 2.1 rows sources, source_runs, jobs,
    # job_tombstones, job_user_states, match_results, job_reports; owner roles purge_owner and
    # admin_owner). Column grants in EXPECTED_COLUMNS.
    "public.sources": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT"}),
        "admin_owner": frozenset({"SELECT", "UPDATE"}),
    },
    "public.source_runs": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT", "INSERT", "UPDATE"}),  # no DELETE (M-3)
        "purge_owner": frozenset({"DELETE"}),
    },
    "public.jobs": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT", "INSERT", "UPDATE"}),
        "admin_owner": frozenset({"SELECT", "UPDATE", "DELETE"}),
    },
    "public.job_tombstones": {
        "app_api": frozenset({"SELECT"}),
        "app_worker": frozenset({"SELECT"}),
        "admin_owner": frozenset({"INSERT"}),
    },
    "public.job_user_states": {
        "app_api": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
        "app_worker": frozenset({"SELECT"}),
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    "public.match_results": {
        "app_api": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
        "app_worker": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    "public.job_reports": {
        "app_api": frozenset({"SELECT", "INSERT"}),  # no worker access at all
        "purge_owner": frozenset({"SELECT", "DELETE"}),
    },
    # 0007_privacy (P1-T21; DATABASE_SCHEMA 2.1, 6.3): no app-role privilege at all.
    "public.deletion_requests": {
        "identity_owner": frozenset({"INSERT"}),
        "purge_owner": frozenset({"SELECT", "UPDATE"}),
    },
    # 0008_admin_ops (P1-T22A; DATABASE_SCHEMA 5.6): security_invoker view, admin_owner only.
    "public.admin_job_reports_v": {"admin_owner": frozenset({"SELECT"})},
}


def _cols(privilege: str, *columns: str) -> frozenset[tuple[str, str]]:
    return frozenset((privilege, c) for c in columns)


EXPECTED_COLUMNS: dict[str, ColumnPrivileges] = {
    # 0005_sources_jobs: the worker updates only scheduler/health state on sources; owner roles
    # read and write only the columns their definers touch (DATABASE_SCHEMA 2.1).
    "public.sources": {
        "app_worker": _cols(
            "UPDATE",
            "next_run_at",
            "last_success_at",
            "last_error_at",
            "consecutive_failures",
            "last_pass_at",
            "last_status_at",
            "consecutive_deferrals",
        ),
    },
    "public.source_runs": {
        "purge_owner": _cols("SELECT", "id", "status", "started_at"),
        # 0009_rg5_fixes: cli_source_status reads the newest run (no error_summary/failures)
        "admin_owner": _cols(
            "SELECT",
            "id",
            "source_id",
            "started_at",
            "finished_at",
            "status",
            "outcome",
            "items_fetched",
            "items_upserted",
            "items_unchanged",
            "items_quarantined",
        ),
    },
    # 0009_rg5_fixes: the invite scrub trigger matches on the address only
    "public.registration_invites": {"purge_owner": _cols("SELECT", "email_normalized")},
    "public.job_reports": {
        # 0008: + job_id, reason, note, created_at, resolved_at (admin_job_reports_v, takedown)
        "admin_owner": _cols(
            "SELECT", "id", "status", "job_id", "reason", "note", "created_at", "resolved_at"
        )
        | _cols("UPDATE", "status", "resolved_by_principal", "resolved_at"),
    },
    # 0008_admin_ops: the takedown reference check reads job_id only.
    "public.job_user_states": {"admin_owner": _cols("SELECT", "job_id")},
    "public.match_results": {"admin_owner": _cols("SELECT", "job_id")},
    "public.background_jobs": {
        "app_api": _cols(
            "INSERT", "id", "type", "payload", "sealed_secret", "dedupe_key", "run_at"
        ),
        "app_worker": _cols(
            "UPDATE",
            "status",
            "run_at",
            "attempts",
            "locked_by",
            "locked_until",
            "last_error",
            "sealed_secret",
            "finished_at",
        ),
        "purge_owner": _cols("SELECT", "id", "type", "status", "payload", "finished_at")
        | _cols("UPDATE", "status", "sealed_secret", "finished_at"),
        "admin_owner": _cols("SELECT", "id", "type", "status", "attempts", "max_attempts")
        # 0009_rg5_fixes: cli_queue_list (never payload, dedupe_key or sealed_secret)
        | _cols("SELECT", "run_at", "last_error")
        | _cols("UPDATE", "status", "run_at", "attempts", "last_error")
        # 0008 (review L-2): a requeued dead job carries no stale lease or finish time
        | _cols("UPDATE", "finished_at", "locked_by", "locked_until", "claimed_at"),
    },
    "public.auth_failure_events": {
        "app_api": _cols("INSERT", "id", "event", "key_hash", "request_id"),
        "purge_owner": _cols("SELECT", "id", "occurred_at"),
    },
    # 0003_identity: no SELECT on password_hash / token_hash for any app role (SEC-DB-05).
    "public.users": {
        "app_api": _cols(
            "SELECT",
            "id",
            "email",
            "email_normalized",
            "role",
            "email_verified_at",
            "status",
            "deletion_requested_at",
            "profile_revision",
            "audit_principal_id",
            "created_at",
            "updated_at",
        )
        | _cols("UPDATE", "profile_revision", "updated_at"),
        "app_worker": _cols(
            "SELECT", "id", "email", "email_normalized", "status", "audit_principal_id"
        ),
        "gate_owner": _cols("SELECT", "id", "status", "role"),
        "audit_owner": _cols("SELECT", "id", "role"),
        "admin_owner": _cols("SELECT", "id", "role", "status"),
        # 0008_admin_ops: cli_deletion_cancel restores the account (users_guard allows it)
        "purge_owner": _cols("UPDATE", "status", "deletion_requested_at", "updated_at"),
    },
    "public.sessions": {
        "app_api": _cols(
            "SELECT",
            "id",
            "user_id",
            "created_at",
            "last_seen_at",
            "idle_expires_at",
            "absolute_expires_at",
            "reauth_at",
            "user_agent_summary",
            "revoked_at",
        ),
        "gate_owner": _cols(
            "SELECT",
            "id",
            "user_id",
            "revoked_at",
            "idle_expires_at",
            "absolute_expires_at",
            "reauth_at",
        ),
    },
    # 0007_privacy: identity_owner reads the status columns only (deletion_status_lookup).
    "public.deletion_requests": {
        "identity_owner": _cols("SELECT", "status", "status_token_hash", "requested_at"),
    },
    "public.one_time_tokens": {
        "app_api": _cols(
            "SELECT", "id", "user_id", "purpose", "expires_at", "consumed_at", "created_at"
        ),
    },
}

# signature (regprocedure text) -> (owner, EXECUTE grantees). DATABASE_SCHEMA 2.4.
_AUDIT_ARGS = "text, text, text, uuid, text, jsonb"
_CTX = "ctx_proof"
EXPECTED_DEFINERS: dict[str, tuple[str, frozenset[str]]] = {
    "public.retention_purge()": ("purge_owner", frozenset({"app_worker"})),
    f"public.audit_append({_AUDIT_ARGS})": ("audit_owner", frozenset({"app_api", "app_worker"})),
    f"public.audit_append_gate(uuid, {_AUDIT_ARGS})": ("audit_owner", frozenset({"gate_owner"})),
    f"public.audit_append_identity(uuid, {_AUDIT_ARGS})": (
        "audit_owner",
        frozenset({"identity_owner"}),
    ),
    f"public.audit_append_admin(uuid, {_AUDIT_ARGS})": ("audit_owner", frozenset({"admin_owner"})),
    f"public.audit_append_purge({_AUDIT_ARGS})": ("audit_owner", frozenset({"purge_owner"})),
    f"public.audit_append_cli({_AUDIT_ARGS})": ("audit_owner", frozenset({"app_migrator"})),
    # the chain core: no EXECUTE grant at all (only its owner, through the wrappers above)
    "public.audit_chain_append(text, text, uuid, text, text, text, uuid, text, jsonb)": (
        "audit_owner",
        frozenset(),
    ),
    # 0003_identity (DATABASE_SCHEMA 2.4, 2.5, 3.5, 3.6)
    "public.users_create_principal()": ("audit_owner", frozenset()),  # trigger only
    f"public.ctx_verify({_CTX}, text, text, uuid, uuid, text[])": (
        "gate_owner",
        frozenset({"identity_owner", "admin_owner"}),
    ),
    "public.session_lookup(bytea)": ("identity_owner", frozenset({"app_api"})),
    "public.token_verify(text, bytea)": ("identity_owner", frozenset({"app_api"})),
    "public.email_recipient_lookup(text)": ("identity_owner", frozenset({"app_worker"})),
    f"public.auth_lookup_user(text, {_CTX})": ("identity_owner", frozenset({"app_api"})),
    f"public.user_register(uuid, text, text, text, bytea, uuid, uuid, bytea, {_CTX})": (
        "identity_owner",
        frozenset({"app_api"}),
    ),
    f"public.session_create(uuid, uuid, bytea, text, {_CTX})": (
        "identity_owner",
        frozenset({"app_api"}),
    ),
    f"public.session_touch({_CTX})": ("identity_owner", frozenset({"app_api"})),
    f"public.session_set_reauth({_CTX})": ("identity_owner", frozenset({"app_api"})),
    f"public.session_revoke(uuid, {_CTX})": ("identity_owner", frozenset({"app_api"})),
    f"public.session_revoke_all(boolean, {_CTX})": ("identity_owner", frozenset({"app_api"})),
    f"public.token_issue(text, text, bytea, {_CTX})": ("identity_owner", frozenset({"app_api"})),
    f"public.email_verify_complete(bytea, {_CTX})": ("identity_owner", frozenset({"app_api"})),
    f"public.password_reset_complete(bytea, text, {_CTX})": (
        "identity_owner",
        frozenset({"app_api"}),
    ),
    f"public.password_change(text, uuid, bytea, {_CTX})": (
        "identity_owner",
        frozenset({"app_api"}),
    ),
    "public.purge_expired_auth()": ("identity_owner", frozenset({"app_worker"})),
    "public.rate_limit_hit(text, bytea, timestamp with time zone, interval)": (
        "limiter_owner",
        frozenset({"app_api"}),
    ),
    "public.rate_limit_purge()": ("limiter_owner", frozenset({"app_worker"})),
    # 0007_privacy (DATABASE_SCHEMA 2.4, 3.6, 6.3)
    f"public.user_set_status(text, bytea, {_CTX})": ("identity_owner", frozenset({"app_api"})),
    "public.deletion_status_lookup(bytea)": ("identity_owner", frozenset({"app_api"})),
    "public.delete_user(uuid)": ("purge_owner", frozenset({"app_worker"})),
    "public.deletion_sla_status()": ("purge_owner", frozenset({"app_worker"})),
    # 0008_admin_ops (P1-T22A owner CLI): EXECUTE app_migrator only, never an app role
    **{
        sig: (owner, frozenset({"app_migrator"}))
        for sig, owner in (
            ("public.cli_source_set_enabled(text, boolean)", "admin_owner"),
            ("public.cli_source_set_hosts(text, text[], text[], text[], text[])", "admin_owner"),
            ("public.cli_job_takedown(uuid, text)", "admin_owner"),
            ("public.cli_report_resolve(uuid, text)", "admin_owner"),
            ("public.cli_job_reports_list(text, integer)", "admin_owner"),
            ("public.cli_queue_retry(uuid)", "admin_owner"),
            ("public.cli_user_set_suspended(text, boolean)", "identity_owner"),
            ("public.cli_user_revoke_sessions(text)", "identity_owner"),
            ("public.cli_deletion_cancel(uuid)", "purge_owner"),
            ("public.cli_deletion_replay(bytea, uuid)", "purge_owner"),
            ("public.cli_deletion_present(bytea[])", "purge_owner"),
        )
    },
    # 0008 (review L-5): the delete_account worker reads a request's status only
    "public.deletion_request_state(uuid)": ("purge_owner", frozenset({"app_worker"})),
    # 0009_rg5_fixes: owner-CLI reads, EXECUTE app_migrator only
    "public.cli_source_status()": ("admin_owner", frozenset({"app_migrator"})),
    "public.cli_queue_list(text, integer)": ("admin_owner", frozenset({"app_migrator"})),
}


# --- Catalog readers ----------------------------------------------------------------------------


def _rows(conn: Connection, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    return [tuple(r) for r in conn.execute(text(sql), params)]


def relations(conn: Connection) -> list[str]:
    """Every non-extension relation in SCHEMAS, as ``schema.name`` (indexes excluded)."""
    return [
        r[0]
        for r in _rows(
            conn,
            "SELECT n.nspname || '.' || c.relname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = ANY(:schemas) AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f') "
            "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d WHERE d.classid = "
            "'pg_catalog.pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e') "
            "ORDER BY 1",
            schemas=list(SCHEMAS),
        )
    ]


def _grantee_sql(column: str) -> str:
    return (
        f"CASE WHEN a.grantee = 0 THEN 'PUBLIC' "
        f"ELSE pg_catalog.pg_get_userbyid(a.grantee) END AS {column}"
    )


def table_privileges(conn: Connection, table: str) -> dict[str, frozenset[str]]:
    result: dict[str, set[str]] = {}
    for grantee, privilege in _rows(
        conn,
        # S608: fixed identifiers only; values are bound parameters.
        f"SELECT {_grantee_sql('g')}, a.privilege_type FROM pg_catalog.pg_class c, "  # noqa: S608
        "LATERAL pg_catalog.aclexplode(c.relacl) a WHERE c.oid = CAST(:t AS regclass)",
        t=table,
    ):
        if grantee in GRANTEES:
            result.setdefault(grantee, set()).add(privilege)
    return {g: frozenset(p) for g, p in result.items()}


def column_privileges(conn: Connection, table: str) -> dict[str, frozenset[tuple[str, str]]]:
    result: dict[str, set[tuple[str, str]]] = {}
    for grantee, privilege, column in _rows(
        conn,
        f"SELECT {_grantee_sql('g')}, a.privilege_type, att.attname "  # noqa: S608
        "FROM pg_catalog.pg_attribute att, LATERAL pg_catalog.aclexplode(att.attacl) a "
        "WHERE att.attrelid = CAST(:t AS regclass) AND att.attnum > 0 AND NOT att.attisdropped",
        t=table,
    ):
        if grantee in GRANTEES:
            result.setdefault(grantee, set()).add((privilege, column))
    return {g: frozenset(p) for g, p in result.items()}


def definers(conn: Connection) -> dict[str, tuple[str, frozenset[str]]]:
    """Every SECURITY DEFINER function outside the system schemas -> (owner, EXECUTE grantees)."""
    result: dict[str, tuple[str, frozenset[str]]] = {}
    for signature, owner, acl_null in _rows(
        conn,
        "SELECT n.nspname || '.' || p.proname || '(' "
        "|| pg_catalog.oidvectortypes(p.proargtypes) || ')', "
        "pg_catalog.pg_get_userbyid(p.proowner), "
        "p.proacl IS NULL FROM pg_catalog.pg_proc p "
        "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
        "WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog', 'information_schema')",
    ):
        grantees = {
            r[0]
            for r in _rows(
                conn,
                f"SELECT {_grantee_sql('g')} FROM pg_catalog.pg_proc p, "  # noqa: S608
                "LATERAL pg_catalog.aclexplode(p.proacl) a "
                "WHERE p.oid = CAST(:f AS regprocedure) AND a.privilege_type = 'EXECUTE' "
                "AND a.grantee <> p.proowner",
                f=signature,
            )
        }
        if acl_null:  # default ACL: PUBLIC holds EXECUTE
            grantees.add("PUBLIC")
        result[signature] = (owner, frozenset(grantees))
    return result


# --- Diff ---------------------------------------------------------------------------------------


def matrix_diff(
    conn: Connection,
    *,
    expected_tables: Mapping[str, TablePrivileges] = EXPECTED_TABLES,
    expected_columns: Mapping[str, ColumnPrivileges] = EXPECTED_COLUMNS,
    expected_definers: Mapping[str, tuple[str, frozenset[str]]] = EXPECTED_DEFINERS,
) -> list[str]:
    """Human-readable mismatches between the live catalog and the matrix (empty = exact)."""
    problems: list[str] = []
    live = relations(conn)
    for rel in live:
        if rel not in expected_tables:
            problems.append(f"unlisted relation {rel} (add it to EXPECTED_TABLES)")
    for rel in expected_tables:
        if rel not in live:
            problems.append(f"listed relation {rel} does not exist")
    for rel in (r for r in live if r in expected_tables):
        want = {g: p for g, p in expected_tables[rel].items() if p}
        got = table_privileges(conn, rel)
        if got != want:
            problems.append(f"{rel}: table privileges {_fmt(got)} != expected {_fmt(want)}")
        want_cols = {g: p for g, p in expected_columns.get(rel, {}).items() if p}
        got_cols = column_privileges(conn, rel)
        if got_cols != want_cols:
            problems.append(
                f"{rel}: column privileges {_fmt(got_cols)} != expected {_fmt(want_cols)}"
            )
    live_definers = definers(conn)
    for sig, (owner, grantees) in sorted(live_definers.items()):
        if "PUBLIC" in grantees:
            problems.append(f"definer {sig} is executable by PUBLIC")
        if sig not in expected_definers:
            problems.append(f"unlisted definer {sig} (owner {owner}; add it to EXPECTED_DEFINERS)")
        elif expected_definers[sig] != (owner, grantees):
            problems.append(
                f"definer {sig}: (owner, execute) {(owner, sorted(grantees))} != expected "
                f"{(expected_definers[sig][0], sorted(expected_definers[sig][1]))}"
            )
    for sig in expected_definers:
        if sig not in live_definers:
            problems.append(f"listed definer {sig} does not exist")
    return problems


def _fmt(value: Mapping[str, frozenset[Any]]) -> str:
    return "{" + ", ".join(f"{k}: {sorted(v)}" for k, v in sorted(value.items())) + "}"
