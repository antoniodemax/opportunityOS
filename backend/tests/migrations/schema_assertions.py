"""pg_catalog assertion helpers (P1-T03 acceptance 3d; TEST_STRATEGY 5 M-catalog).

Hand-written objects (RLS policies, grants, triggers, definer functions, views) are invisible
to Alembic autogenerate, so they are asserted by reading the catalog. Every helper is a plain
read query; tests call them on a connection as any role (the catalogs are world-readable).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

APP_ROLES = ("app_api", "app_worker")
OWNER_ROLES = (
    "gate_owner",
    "identity_owner",
    "audit_owner",
    "purge_owner",
    "admin_owner",
    "limiter_owner",
)
MIGRATOR = "app_migrator"
ALL_PROJECT_ROLES = (MIGRATOR, *APP_ROLES, *OWNER_ROLES)


def _rows(conn: Connection, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in conn.execute(text(sql), params)]


def _scalar(conn: Connection, sql: str, **params: Any) -> Any:
    return conn.execute(text(sql), params).scalar_one()


# --- Roles (SEC-DB-10) ------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleAttributes:
    name: str
    superuser: bool
    bypassrls: bool
    createrole: bool
    createdb: bool
    replication: bool
    canlogin: bool


def role_attributes(conn: Connection, role: str) -> RoleAttributes:
    row = conn.execute(
        text(
            "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, "
            "rolreplication, rolcanlogin FROM pg_catalog.pg_roles WHERE rolname = :r"
        ),
        {"r": role},
    ).one()
    return RoleAttributes(*row)


@dataclass(frozen=True)
class Membership:
    role: str
    member: str
    admin: bool
    inherit: bool
    set: bool


def memberships_of(conn: Connection, member: str) -> list[Membership]:
    """Every pg_auth_members row with ``member`` as the member (roles it belongs to)."""
    rows = _rows(
        conn,
        "SELECT r.rolname, m.rolname, am.admin_option, am.inherit_option, am.set_option "
        "FROM pg_catalog.pg_auth_members am "
        "JOIN pg_catalog.pg_roles r ON r.oid = am.roleid "
        "JOIN pg_catalog.pg_roles m ON m.oid = am.member "
        "WHERE m.rolname = :member ORDER BY r.rolname",
        member=member,
    )
    return [Membership(*row) for row in rows]


def members_of(conn: Connection, role: str) -> list[str]:
    """Roles that are members of ``role``."""
    return [
        row[0]
        for row in _rows(
            conn,
            "SELECT m.rolname FROM pg_catalog.pg_auth_members am "
            "JOIN pg_catalog.pg_roles r ON r.oid = am.roleid "
            "JOIN pg_catalog.pg_roles m ON m.oid = am.member "
            "WHERE r.rolname = :role ORDER BY 1",
            role=role,
        )
    ]


def parameter_acl_grantees(conn: Connection) -> list[tuple[str, str]]:
    """(parameter, aclitem) rows from pg_parameter_acl (GRANT SET / ALTER SYSTEM)."""
    return _rows(
        conn,
        "SELECT parname, unnest(paracl)::text FROM pg_catalog.pg_parameter_acl ORDER BY 1, 2",
    )


def role_settings(conn: Connection, role: str) -> dict[str, str]:
    """``ALTER ROLE ... SET`` values that apply in every database (setdatabase = 0)."""
    rows = _rows(
        conn,
        "SELECT unnest(s.setconfig) FROM pg_catalog.pg_db_role_setting s "
        "JOIN pg_catalog.pg_roles r ON r.oid = s.setrole "
        "WHERE r.rolname = :role AND s.setdatabase = 0",
        role=role,
    )
    return dict(item[0].split("=", 1) for item in rows)


# --- Database and schema privileges -----------------------------------------------------------


def has_database_privilege(conn: Connection, role: str, privilege: str) -> bool:
    return bool(
        _scalar(
            conn,
            "SELECT pg_catalog.has_database_privilege(:r, pg_catalog.current_database(), :p)",
            r=role,
            p=privilege,
        )
    )


def has_schema_privilege(conn: Connection, role: str, schema: str, privilege: str) -> bool:
    return bool(
        _scalar(
            conn,
            "SELECT pg_catalog.has_schema_privilege(:r, :s, :p)",
            r=role,
            s=schema,
            p=privilege,
        )
    )


def has_table_privilege(conn: Connection, role: str, table: str, privilege: str) -> bool:
    return bool(
        _scalar(
            conn, "SELECT pg_catalog.has_table_privilege(:r, :t, :p)", r=role, t=table, p=privilege
        )
    )


def has_function_privilege(conn: Connection, role: str, signature: str) -> bool:
    return bool(
        _scalar(
            conn,
            "SELECT pg_catalog.has_function_privilege(:r, :f, 'EXECUTE')",
            r=role,
            f=signature,
        )
    )


def public_can_execute(conn: Connection, signature: str) -> bool:
    """True if PUBLIC holds EXECUTE (NULL proacl means the default, which grants PUBLIC)."""
    return bool(
        _scalar(
            conn,
            "SELECT p.proacl IS NULL OR EXISTS ("
            "  SELECT 1 FROM pg_catalog.aclexplode(p.proacl) a"
            "  WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')"
            " FROM pg_catalog.pg_proc p WHERE p.oid = CAST(:f AS regprocedure)",
            f=signature,
        )
    )


# --- RLS, policies, triggers, functions, views ------------------------------------------------


def rls_flags(conn: Connection, table: str) -> tuple[bool, bool]:
    """(relrowsecurity, relforcerowsecurity)."""
    row = conn.execute(
        text(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_catalog.pg_class "
            "WHERE oid = CAST(:t AS regclass)"
        ),
        {"t": table},
    ).one()
    return bool(row[0]), bool(row[1])


@dataclass(frozen=True)
class Policy:
    name: str
    roles: tuple[str, ...]
    cmd: str
    using: str | None
    check: str | None


def policies(conn: Connection, table: str) -> list[Policy]:
    schema, _, name = table.rpartition(".")
    rows = _rows(
        conn,
        "SELECT policyname, roles, cmd, qual, with_check FROM pg_catalog.pg_policies "
        "WHERE schemaname = :s AND tablename = :t ORDER BY policyname",
        s=schema or "public",
        t=name,
    )
    return [Policy(r[0], tuple(r[1]), r[2], r[3], r[4]) for r in rows]


@dataclass(frozen=True)
class Trigger:
    name: str
    enabled: str  # 'O' origin, 'A' always, 'R' replica, 'D' disabled
    function: str
    statement_level: bool


def triggers(conn: Connection, table: str) -> list[Trigger]:
    rows = _rows(
        conn,
        "SELECT t.tgname, t.tgenabled, t.tgfoid::regproc::text, (t.tgtype & 1) = 0 "
        "FROM pg_catalog.pg_trigger t WHERE t.tgrelid = CAST(:t AS regclass) "
        "AND NOT t.tgisinternal ORDER BY t.tgname",
        t=table,
    )
    return [Trigger(r[0], r[1], r[2], bool(r[3])) for r in rows]


def non_always_triggers(conn: Connection) -> list[tuple[str, str]]:
    """User triggers in schema public that are not ENABLE ALWAYS (must be empty, L-2)."""
    return _rows(
        conn,
        "SELECT c.relname, t.tgname FROM pg_catalog.pg_trigger t "
        "JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND NOT t.tgisinternal AND t.tgenabled <> 'A' ORDER BY 1, 2",
    )


@dataclass(frozen=True)
class FunctionInfo:
    owner: str
    security_definer: bool
    config: tuple[str, ...]


def function_info(conn: Connection, signature: str) -> FunctionInfo:
    row = conn.execute(
        text(
            "SELECT pg_catalog.pg_get_userbyid(p.proowner), p.prosecdef, "
            "COALESCE(p.proconfig, ARRAY[]::text[]) FROM pg_catalog.pg_proc p "
            "WHERE p.oid = CAST(:f AS regprocedure)"
        ),
        {"f": signature},
    ).one()
    return FunctionInfo(row[0], bool(row[1]), tuple(row[2]))


def definer_functions(conn: Connection) -> list[tuple[str, str, tuple[str, ...]]]:
    """(signature, owner, proconfig) for every SECURITY DEFINER function outside pg_catalog."""
    rows = _rows(
        conn,
        "SELECT n.nspname || '.' || p.proname || '(' "
        "|| pg_catalog.oidvectortypes(p.proargtypes) || ')', "
        "pg_catalog.pg_get_userbyid(p.proowner), "
        "COALESCE(p.proconfig, ARRAY[]::text[]) FROM pg_catalog.pg_proc p "
        "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
        "WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1",
    )
    return [(r[0], r[1], tuple(r[2])) for r in rows]


def views_without_security_invoker(conn: Connection) -> list[str]:
    return [
        r[0]
        for r in _rows(
            conn,
            "SELECT c.oid::regclass::text FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind = 'v' AND n.nspname = 'public' "
            "AND NOT COALESCE('security_invoker=true' = ANY(c.reloptions), false) ORDER BY 1",
        )
    ]


# --- Whole-catalog snapshot (downgrade rehearsal, TEST_STRATEGY 5 M-down) ----------------------

_SNAPSHOT_QUERIES: dict[str, str] = {
    "schemas": "SELECT nspname, pg_catalog.pg_get_userbyid(nspowner), "
    "COALESCE(nspacl::text, '') FROM pg_catalog.pg_namespace "
    "WHERE nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema' ORDER BY 1",
    "extensions": "SELECT e.extname, n.nspname FROM pg_catalog.pg_extension e "
    "JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace ORDER BY 1",
    "relations": "SELECT n.nspname, c.relname, c.relkind, COALESCE(c.relacl::text, ''), "
    "c.relrowsecurity, c.relforcerowsecurity, COALESCE(c.reloptions::text, '') "
    "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname NOT LIKE 'pg\\_%' AND n.nspname <> 'information_schema' ORDER BY 1, 2",
    "columns": "SELECT table_schema, table_name, column_name, data_type, is_nullable, "
    "COALESCE(column_default, '') FROM information_schema.columns "
    "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2, 3",
    "constraints": "SELECT conrelid::regclass::text, conname, "
    "pg_catalog.pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint "
    "WHERE connamespace NOT IN (SELECT oid FROM pg_catalog.pg_namespace "
    "WHERE nspname IN ('pg_catalog', 'information_schema')) ORDER BY 1, 2",
    "indexes": "SELECT schemaname, tablename, indexname, indexdef FROM pg_catalog.pg_indexes "
    "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2, 3",
    "triggers": "SELECT tgrelid::regclass::text, tgname, tgenabled, "
    "pg_catalog.pg_get_triggerdef(oid) FROM pg_catalog.pg_trigger "
    "WHERE NOT tgisinternal ORDER BY 1, 2",
    "policies": "SELECT schemaname, tablename, policyname, roles::text, cmd, "
    "COALESCE(qual, ''), COALESCE(with_check, '') FROM pg_catalog.pg_policies ORDER BY 1, 2, 3",
    "functions": "SELECT p.oid::regprocedure::text, pg_catalog.pg_get_userbyid(p.proowner), "
    "p.prosecdef, COALESCE(p.proconfig::text, ''), COALESCE(p.proacl::text, ''), "
    "pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p "
    "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
    "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1",
    "default_acl": "SELECT pg_catalog.pg_get_userbyid(defaclrole), defaclnamespace, "
    "defaclobjtype, defaclacl::text FROM pg_catalog.pg_default_acl ORDER BY 1, 2, 3",
}


def catalog_snapshot(conn: Connection) -> dict[str, list[tuple[Any, ...]]]:
    return {name: _rows(conn, sql) for name, sql in _SNAPSHOT_QUERIES.items()}
