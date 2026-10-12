"""Expand/contract lint for migration files (P1-T03 acceptance 5; TEST_STRATEGY 5 NFR-REL-4.2).

Flags, inside ``upgrade()`` and every other module-level function except ``downgrade()``
(downgrades legitimately drop what upgrade created; helpers that ``upgrade()`` calls are linted
too, P1-T07):
- ``op.drop_column`` / ``op.drop_table``                         rule ``drop``
- ``op.alter_column(..., type_=...)``                             rule ``type-change``
- ``op.create_index`` without ``postgresql_concurrently=True``    rule ``index-not-concurrent``
- SQL strings in ``op.execute``: DROP TABLE / DROP COLUMN / ALTER COLUMN ... TYPE /
  CREATE [UNIQUE] INDEX without CONCURRENTLY                    same rules
A finding is accepted only with an annotation on the same line or the line above:
    # migration-lint: allow <rule> -- <expand/contract plan reference>
The plan reference is mandatory (non-empty text after ``--``).
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

_ALLOW = re.compile(r"#\s*migration-lint:\s*allow\s+(?P<rule>[a-z-]+)\s+--\s+\S")
_SQL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("drop", re.compile(r"\bDROP\s+TABLE\b", re.I)),
    ("drop", re.compile(r"\bDROP\s+COLUMN\b", re.I)),
    ("type-change", re.compile(r"\bALTER\s+COLUMN\s+\S+\s+(SET\s+DATA\s+)?TYPE\b", re.I)),
    (
        "index-not-concurrent",
        re.compile(r"\bCREATE\s+(UNIQUE\s+)?INDEX\b(?!\s+CONCURRENTLY)", re.I),
    ),
)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "op"
    ):
        return func.attr
    return None


def _kw(node: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in node.keywords if k.arg == name), None)


def _strings(node: ast.AST) -> list[str]:
    return [
        n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]


def _rules_for_call(node: ast.Call) -> list[str]:
    name = _call_name(node)
    if name in ("drop_column", "drop_table"):
        return ["drop"]
    if name == "alter_column" and _kw(node, "type_") is not None:
        return ["type-change"]
    if name == "create_index":
        concurrently = _kw(node, "postgresql_concurrently")
        if not (isinstance(concurrently, ast.Constant) and concurrently.value is True):
            return ["index-not-concurrent"]
    if name == "execute":
        found = []
        for text in _strings(node):
            found += [rule for rule, pattern in _SQL_RULES if pattern.search(text)]
        return found
    return []


def lint_source(source: str, path: str = "<string>") -> list[Finding]:
    tree = ast.parse(source)
    lines = source.splitlines()
    findings: list[Finding] = []
    for fn in tree.body:
        if not (isinstance(fn, ast.FunctionDef) and fn.name != "downgrade"):
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            for rule in _rules_for_call(node):
                window = lines[max(node.lineno - 2, 0) : node.lineno]
                allowed = {m["rule"] for line in window if (m := _ALLOW.search(line))}
                if rule not in allowed:
                    findings.append(Finding(path, node.lineno, rule))
    return findings


def lint_directory(directory: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(directory.glob("*.py")):
        findings += lint_source(path.read_text(encoding="utf-8"), str(path))
    return findings
