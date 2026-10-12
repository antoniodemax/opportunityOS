"""Diff the tenant table registry against the live catalog (P1-T08 acceptance 1 and 6)."""

from __future__ import annotations

from collections.abc import Mapping

from app.platform.registry import Ownership, TableEntry
from sqlalchemy import Connection, text

_TABLES_SQL = """
SELECT n.nspname || '.' || c.relname, c.relrowsecurity, c.relforcerowsecurity,
       EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
               WHERE a.attrelid = c.oid AND a.attname = 'user_id'
                 AND a.attnum > 0 AND NOT a.attisdropped)
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
ORDER BY 1
"""

_POLICY_SQL = """
SELECT qual, with_check FROM pg_catalog.pg_policies
WHERE schemaname = :s AND tablename = :t AND cmd = 'ALL' AND roles = '{public}'
"""


def _has_user_policy(conn: Connection, table: str, column: str) -> bool:
    schema, _, name = table.partition(".")
    expected = f"({column} = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)"
    for qual, check in conn.execute(text(_POLICY_SQL), {"s": schema, "t": name}):
        if qual == expected and check == expected:
            return True
    return False


def registry_violations(conn: Connection, tables: Mapping[str, TableEntry]) -> list[str]:
    problems: list[str] = []
    live = {
        row[0]: (bool(row[1]), bool(row[2]), bool(row[3]))
        for row in conn.execute(text(_TABLES_SQL))
    }
    for name, entry in tables.items():
        if entry.planned is not None:
            if name in live:
                problems.append(
                    f"{name}: listed as planned ({entry.planned}) but exists; update the registry"
                )
        elif name not in live:
            problems.append(f"{name}: listed but not in the schema")
    for name, (enabled, forced, has_user_id) in live.items():
        found = tables.get(name)
        if found is None:
            problems.append(f"{name}: not in the tenant table registry")
        user_owned = found is not None and found.ownership in (Ownership.U, Ownership.C)
        if has_user_id and found is not None and not user_owned:
            problems.append(f"{name}: has user_id but is class {found.ownership} (must be U or C)")
        if has_user_id or user_owned:
            label = "has user_id" if has_user_id else f"class {found.ownership if found else '?'}"
            if not enabled:
                problems.append(f"{name}: {label} but RLS is not enabled")
            if not forced:
                problems.append(f"{name}: {label} but RLS is not forced")
        if (
            user_owned
            and found is not None
            and found.owner_column
            and not _has_user_policy(conn, name, found.owner_column)
        ):
            problems.append(f"{name}: no fail-closed app.user_id policy on {found.owner_column}")
    return problems
