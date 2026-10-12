"""``prosrc`` unqualified-name lint (DATABASE_SCHEMA 2.4 rule 7, SEC-DB-08).

Moved from the P1-T06 spike prototype (backend/spikes/rls_pooling/definer_lint.py) in P1-T07;
the spike copy is throwaway and is deleted with the spike.

Flags, in a function body (comments and string literals removed):
- an identifier right after FROM / JOIN / INTO / UPDATE / PERFORM that is not schema-qualified
  and not a PL/pgSQL variable, parameter or OUT column (``v_*``, ``p_*``, ``o_*``);
- a call ``name(`` that is not schema-qualified, unless ``name`` is SQL grammar that cannot be
  shadowed (IN, EXISTS, COALESCE, NULLIF, EXTRACT, VALUES, ...).
So every relation and function, built-ins included, must be written ``schema.name``
(``public.notes``, ``pg_catalog.count``), which makes search_path irrelevant to resolution.
Known limits (acceptable for a lint backing the search_path pin and TEMP revoke): quoted
identifiers, operators and type names are not checked; dynamic SQL is forbidden separately.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import Connection, text

_COMMENT_LINE = re.compile(r"--[^\n]*")
_COMMENT_BLOCK = re.compile(r"/\*.*?\*/", re.S)
_STRING = re.compile(r"'(?:[^']|'')*'")
_RELATION_POSITION = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|PERFORM)\s+(?P<name>[A-Za-z_][\w$]*(?:\s*\.\s*[A-Za-z_][\w$]*)?)",
    re.I,
)
_CALL = re.compile(r"(?<![\w.$])(?P<name>[A-Za-z_][\w$]*)\s*\(")

_VARIABLE_PREFIXES = ("v_", "p_", "o_")
_RELATION_KEYWORDS = frozenset(
    {"strict", "set", "of", "skip", "nowait", "new", "old", "only", "lateral"}
)
_GRAMMAR = frozenset(
    {
        "in",
        "any",
        "all",
        "some",
        "exists",
        "values",
        "coalesce",
        "nullif",
        "greatest",
        "least",
        "row",
        "cast",
        "extract",
        "if",
        "elsif",
        "while",
        "and",
        "or",
        "not",
        "when",
        "then",
        "else",
        "return",
        "query",
        "select",
        "where",
        "on",
        "as",
        "using",
        "over",
        "filter",
        "case",
        "is",
        "array",
        "loop",
        "returning",
        "conflict",
        "by",
        "distinct",
        "from",
        "join",
        "into",
        "check",
        "with",
        "numeric",
        "decimal",
        "varchar",
        "char",
        "timestamp",
        "timestamptz",
        "interval",
    }
)


@dataclass(frozen=True)
class Finding:
    function: str
    token: str
    kind: str  # "relation" | "call"


def _strip(source: str) -> str:
    source = _COMMENT_BLOCK.sub(" ", source)
    source = _COMMENT_LINE.sub(" ", source)
    return _STRING.sub("''", source)


def lint_source(function: str, source: str) -> list[Finding]:
    body = _strip(source)
    findings: list[Finding] = []
    seen: set[str] = set()

    def add(token: str, kind: str) -> None:
        if token.lower() not in seen:
            seen.add(token.lower())
            findings.append(Finding(function, token, kind))

    for match in _RELATION_POSITION.finditer(body):
        name = match["name"]
        if "." in name or name.lower() in _RELATION_KEYWORDS:
            continue
        if name.lower().startswith(_VARIABLE_PREFIXES):
            continue
        add(name, "relation")
    for match in _CALL.finditer(body):
        name = match["name"]
        if name.lower() in _GRAMMAR:
            continue
        add(name, "call")
    return findings


def _functions(conn: Connection) -> list[tuple[str, str]]:
    """(signature, prosrc) of every non-extension SQL/PLpgSQL function in schema public."""
    rows = conn.execute(
        text(
            "SELECT n.nspname || '.' || p.proname || '(' "
            "|| pg_catalog.oidvectortypes(p.proargtypes) || ')', p.prosrc "
            "FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_catalog.pg_language l ON l.oid = p.prolang "
            "WHERE n.nspname = 'public' AND l.lanname IN ('sql', 'plpgsql') "
            "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d WHERE d.objid = p.oid "
            "AND d.deptype = 'e') ORDER BY 1"
        )
    )
    return [(r[0], r[1]) for r in rows]


def lint_database(conn: Connection) -> list[Finding]:
    return [f for sig, src in _functions(conn) for f in lint_source(sig, src)]


def linted_count(conn: Connection) -> int:
    return len(_functions(conn))
