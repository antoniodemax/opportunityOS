"""Privilege-matrix catalog check (SEC-DB-09 skeleton; P1-T06 acceptance 9).

DATABASE_SCHEMA 2.1 (privilege matrix) and 2.4 (definer list) are the single source of truth.
This module mirrors them as data and diffs the live catalog against it. It GROWS WITH EVERY
TABLE TASK: a migration that adds a relation, a grant, a column grant or a SECURITY DEFINER
function fails ``test_privilege_matrix`` until the entry is added here, in the same PR, matching
the documented matrix (P1-T07 audit/queue, P1-T08 sources/jobs, P1-T09/T10 identity, ...).

Scope of each check:
- every relation in schemas ``public`` and ``ext`` (tables, views, sequences, ...) is listed;
- table-level privileges of PUBLIC, ``app_api`` and ``app_worker`` equal the listed set exactly;
- column-level privileges of those grantees equal the listed set exactly;
- every SECURITY DEFINER function is listed with its owner and EXACT EXECUTE grantees
  (PUBLIC never).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import Connection, text

GRANTEES = ("PUBLIC", "app_api", "app_worker")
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
}

EXPECTED_COLUMNS: dict[str, ColumnPrivileges] = {}

# signature (regprocedure text) -> (owner, EXECUTE grantees). DATABASE_SCHEMA 2.4.
EXPECTED_DEFINERS: dict[str, tuple[str, frozenset[str]]] = {}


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
