"""Hand-written DDL helpers for migrations (P1-T03; DATABASE_SCHEMA 2.1, 2.3, 2.4, 11).

Autogenerate cannot see RLS policies, grants, triggers or functions, so every such object is
created through these helpers and asserted by the catalog tests (tests/migrations).

Each helper has two forms:
- ``<name>_sql(...) -> list[str]``: the exact statements (pure, unit-testable);
- ``<name>(...)``: runs those statements with ``alembic.op.execute`` inside a migration.

Only validated identifiers are interpolated; no value ever reaches these strings.

Owner roles and ALTER ... OWNER (P1-T03 decision, see infra/postgres/README.md):
``app_migrator`` is a member of every owner role WITH INHERIT FALSE, SET TRUE (granted by
``infra/postgres/grants.sql``). PostgreSQL requires the caller of ``ALTER FUNCTION ... OWNER
TO r`` to be able to ``SET ROLE r`` and requires ``r`` to hold CREATE on the function's schema.
The helper therefore grants CREATE on the schema to the owner role, changes the owner and
revokes CREATE again, all inside the migration transaction, so no owner role keeps CREATE.
Because the membership does not inherit, later changes to an owned function (CREATE OR
REPLACE, ALTER) run inside ``as_owner_sql`` (SET ROLE <owner> ... RESET ROLE); a replaced
function must be re-hardened (CREATE OR REPLACE resets its SET clauses). app_migrator can still
DROP such a function directly because it owns schema public (via pg_database_owner).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

APP_ROLES: tuple[str, ...] = ("app_api", "app_worker")
OWNER_ROLES: tuple[str, ...] = (
    "gate_owner",
    "identity_owner",
    "audit_owner",
    "purge_owner",
    "admin_owner",
    "limiter_owner",
)
MIGRATOR_ROLE = "app_migrator"
GRANTEE_ROLES: frozenset[str] = frozenset((*APP_ROLES, *OWNER_ROLES, MIGRATOR_ROLE))

DEFINER_SEARCH_PATH = "pg_catalog, pg_temp"

_IDENT = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_QUALIFIED = re.compile(r"(?P<schema>[a-z_][a-z0-9_]{0,62})\.(?P<name>[a-z_][a-z0-9_]{0,62})")
_SIGNATURE = re.compile(
    r"(?P<schema>[a-z_][a-z0-9_]{0,62})\.(?P<name>[a-z_][a-z0-9_]{0,62})"
    r"\((?P<args>[a-z0-9_ ,.\[\]]*)\)"
)
_PRIVILEGE = re.compile(
    r"(SELECT|INSERT|UPDATE|DELETE|REFERENCES)"
    r"( \((?P<cols>[a-z_][a-z0-9_]{0,62}(, [a-z_][a-z0-9_]{0,62})*)\))?"
)
_TRIGGER_TIMING = re.compile(
    r"(BEFORE|AFTER) (INSERT|UPDATE|DELETE|TRUNCATE)( OR (INSERT|UPDATE|DELETE|TRUNCATE))*"
)


class HelperArgumentError(ValueError):
    """A helper received an identifier, role or privilege outside its allow-list."""


def _ident(value: str) -> str:
    if not _IDENT.fullmatch(value):
        raise HelperArgumentError(f"invalid identifier: {value!r}")
    return value


def _table(value: str) -> tuple[str, str]:
    """``table`` or ``schema.table`` -> (schema, table); default schema ``public``."""
    match = _QUALIFIED.fullmatch(value)
    if match:
        return match["schema"], match["name"]
    return "public", _ident(value)


def _qualified(value: str) -> str:
    schema, name = _table(value)
    return f"{schema}.{name}"


def _signature(value: str) -> tuple[str, str]:
    """Schema-qualified function signature -> (signature, schema)."""
    match = _SIGNATURE.fullmatch(value)
    if not match:
        raise HelperArgumentError(f"function signature must be schema.name(args): {value!r}")
    return value, match["schema"]


def _roles(roles: Iterable[str], allowed: Iterable[str]) -> list[str]:
    allowed_set = frozenset(allowed)
    result = list(dict.fromkeys(roles))
    for role in result:
        if role not in allowed_set:
            raise HelperArgumentError(f"role not allowed here: {role!r}")
    return result


def _privileges(privileges: Sequence[str]) -> list[str]:
    for privilege in privileges:
        if not _PRIVILEGE.fullmatch(privilege):
            raise HelperArgumentError(f"invalid privilege: {privilege!r}")
    return list(privileges)


# --- RLS (DATABASE_SCHEMA 2.3) ---------------------------------------------------------------


def enable_user_rls_sql(table: str, column: str = "user_id") -> list[str]:
    """ENABLE + FORCE RLS and the fail-closed user policy keyed on ``app.user_id``."""
    qualified = _qualified(table)
    _, name = _table(table)
    col = _ident(column)
    predicate = f"{col} = NULLIF(pg_catalog.current_setting('app.user_id', true), '')::uuid"
    return [
        f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY {name}_user_isolation ON {qualified} "
        f"USING ({predicate}) WITH CHECK ({predicate})",
    ]


def owner_policy_sql(table: str, owner: str) -> list[str]:
    """Explicit permissive policy for a definer owner role (2.1: visible and testable)."""
    qualified = _qualified(table)
    _, name = _table(table)
    (role,) = _roles([owner], OWNER_ROLES)
    return [f"CREATE POLICY {name}_{role} ON {qualified} TO {role} USING (true) WITH CHECK (true)"]


# --- Grants (DATABASE_SCHEMA 2.1 privilege matrix) --------------------------------------------


def grant_app_roles_sql(
    table: str, *, api: Sequence[str] = (), worker: Sequence[str] = ()
) -> list[str]:
    """Re-assert the app-role grants on one table exactly (idempotent).

    Everything is revoked from PUBLIC, ``app_api`` and ``app_worker`` first, then only the
    listed privileges are granted, e.g. ``api=("SELECT", "UPDATE (profile_revision)")``.
    """
    qualified = _qualified(table)
    statements = [f"REVOKE ALL ON TABLE {qualified} FROM PUBLIC, app_api, app_worker"]
    for role, privileges in (("app_api", api), ("app_worker", worker)):
        checked = _privileges(privileges)
        if checked:
            statements.append(f"GRANT {', '.join(checked)} ON TABLE {qualified} TO {role}")
    return statements


def grant_owner_role_sql(table: str, owner: str, privileges: Sequence[str]) -> list[str]:
    """Table privileges of a NOLOGIN owner role (DATABASE_SCHEMA 2.1 "Owner roles" table).

    Additive (GRANT only): the owner roles hold nothing until a migration grants it, and the
    privilege-matrix test (SEC-DB-09) asserts the exact result.
    """
    qualified = _qualified(table)
    (role,) = _roles([owner], OWNER_ROLES)
    checked = _privileges(privileges)
    if not checked:
        raise HelperArgumentError("privileges must not be empty")
    return [f"GRANT {', '.join(checked)} ON TABLE {qualified} TO {role}"]


# --- SECURITY DEFINER template (DATABASE_SCHEMA 2.4) -----------------------------------------


def harden_definer_function_sql(signature: str, owner: str, execute_to: Sequence[str]) -> list[str]:
    """Apply the 2.4 template to an existing function created by the migration.

    ``SECURITY DEFINER``; ``search_path = pg_catalog, pg_temp``; EXECUTE revoked from PUBLIC
    and granted only to ``execute_to``; ownership moved to the NOLOGIN ``owner`` role.
    """
    sig, schema = _signature(signature)
    (role,) = _roles([owner], OWNER_ROLES)
    grantees = _roles(execute_to, GRANTEE_ROLES)
    if not grantees:
        raise HelperArgumentError("execute_to must name at least one role")
    # The migrating role's own grant is an owner ACL entry until the ownership moves, and
    # ALTER ... OWNER rewrites the old owner's entries to the new owner, so EXECUTE for
    # app_migrator (audit_append_cli, the owner CLI) is granted by the new owner afterwards.
    others = [g for g in grantees if g != MIGRATOR_ROLE]
    statements = [
        f"ALTER FUNCTION {sig} SECURITY DEFINER",
        f"ALTER FUNCTION {sig} SET search_path = {DEFINER_SEARCH_PATH}",
        f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC",
    ]
    if others:
        statements.append(f"GRANT EXECUTE ON FUNCTION {sig} TO {', '.join(others)}")
    statements += _with_transient_create(schema, role, [f"ALTER FUNCTION {sig} OWNER TO {role}"])
    if MIGRATOR_ROLE in grantees:
        statements += [
            f"SET LOCAL ROLE {role}",
            f"GRANT EXECUTE ON FUNCTION {sig} TO {MIGRATOR_ROLE}",
            "RESET ROLE",
        ]
    return statements


def harden_internal_definer_function_sql(signature: str, owner: str) -> list[str]:
    """The 2.4 template for a definer that NOBODY may execute (only its owner, from other
    definers it owns), e.g. the audit chain core ``audit_chain_append``."""
    sig, schema = _signature(signature)
    (role,) = _roles([owner], OWNER_ROLES)
    statements = [
        f"ALTER FUNCTION {sig} SECURITY DEFINER",
        f"ALTER FUNCTION {sig} SET search_path = {DEFINER_SEARCH_PATH}",
        f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC",
    ]
    statements += _with_transient_create(schema, role, [f"ALTER FUNCTION {sig} OWNER TO {role}"])
    return statements


def harden_invoker_function_sql(signature: str) -> list[str]:
    """Trigger/invoker functions: pinned search_path, no PUBLIC EXECUTE (2.4 trigger list)."""
    sig, _ = _signature(signature)
    return [
        f"ALTER FUNCTION {sig} SECURITY INVOKER",
        f"ALTER FUNCTION {sig} SET search_path = {DEFINER_SEARCH_PATH}",
        f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC",
    ]


def _with_transient_create(schema: str, role: str, statements: list[str]) -> list[str]:
    schema = _ident(schema)
    return [
        f"GRANT CREATE ON SCHEMA {schema} TO {role}",
        *statements,
        f"REVOKE CREATE ON SCHEMA {schema} FROM {role}",
    ]


def as_owner_sql(owner: str, statements: Sequence[str], schema: str = "public") -> list[str]:
    """Run statements as an owner role (replace or drop a function it owns).

    ``app_migrator`` holds SET (not INHERIT) on owner roles; CREATE on the schema is granted
    for the duration only.
    """
    (role,) = _roles([owner], OWNER_ROLES)
    return _with_transient_create(
        schema, role, [f"SET LOCAL ROLE {role}", *statements, "RESET ROLE"]
    )


# --- Triggers, TRUNCATE guard, views (DATABASE_SCHEMA 2.1 L-1/L-2, 2.3 M-2) -------------------


def create_trigger_sql(
    name: str,
    table: str,
    timing: str,
    function: str,
    *,
    for_each: str = "ROW",
) -> list[str]:
    """CREATE TRIGGER, then ENABLE ALWAYS so ``session_replication_role`` cannot silence it."""
    trigger = _ident(name)
    qualified = _qualified(table)
    if not _TRIGGER_TIMING.fullmatch(timing):
        raise HelperArgumentError(f"invalid trigger timing: {timing!r}")
    if for_each not in ("ROW", "STATEMENT"):
        raise HelperArgumentError(f"invalid FOR EACH: {for_each!r}")
    fn = _qualified(function)
    return [
        f"CREATE TRIGGER {trigger} {timing} ON {qualified} "
        f"FOR EACH {for_each} EXECUTE FUNCTION {fn}()",
        f"ALTER TABLE {qualified} ENABLE ALWAYS TRIGGER {trigger}",
    ]


BLOCK_TRUNCATE_FUNCTION = "public.block_truncate"


def block_truncate_sql(table: str) -> list[str]:
    """Statement-level BEFORE TRUNCATE trigger (raises unless current_user = app_migrator)."""
    _, name = _table(table)
    return create_trigger_sql(
        f"{name}_block_truncate",
        table,
        "BEFORE TRUNCATE",
        BLOCK_TRUNCATE_FUNCTION,
        for_each="STATEMENT",
    )


def create_view_sql(name: str, select_sql: str) -> list[str]:
    """Every view is ``security_invoker`` so the caller's RLS applies (M-2, APR-T-67).

    ``select_sql`` is reviewed migration code, never runtime input.
    """
    return [f"CREATE VIEW {_qualified(name)} WITH (security_invoker = true) AS {select_sql}"]


# --- alembic.op wrappers ------------------------------------------------------------------------


def _run(statements: Iterable[str]) -> None:
    from alembic import op

    for statement in statements:
        op.execute(statement)


def enable_user_rls(table: str, column: str = "user_id") -> None:
    _run(enable_user_rls_sql(table, column))


def owner_policy(table: str, owner: str) -> None:
    _run(owner_policy_sql(table, owner))


def grant_app_roles(table: str, *, api: Sequence[str] = (), worker: Sequence[str] = ()) -> None:
    _run(grant_app_roles_sql(table, api=api, worker=worker))


def harden_definer_function(signature: str, owner: str, execute_to: Sequence[str]) -> None:
    _run(harden_definer_function_sql(signature, owner, execute_to))


def grant_owner_role(table: str, owner: str, privileges: Sequence[str]) -> None:
    _run(grant_owner_role_sql(table, owner, privileges))


def harden_internal_definer_function(signature: str, owner: str) -> None:
    _run(harden_internal_definer_function_sql(signature, owner))


def harden_invoker_function(signature: str) -> None:
    _run(harden_invoker_function_sql(signature))


def as_owner(owner: str, statements: Sequence[str], schema: str = "public") -> None:
    _run(as_owner_sql(owner, statements, schema))


def create_trigger(
    name: str, table: str, timing: str, function: str, *, for_each: str = "ROW"
) -> None:
    _run(create_trigger_sql(name, table, timing, function, for_each=for_each))


def block_truncate(table: str) -> None:
    _run(block_truncate_sql(table))


def create_view(name: str, select_sql: str) -> None:
    _run(create_view_sql(name, select_sql))
