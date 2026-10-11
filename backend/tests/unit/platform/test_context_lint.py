"""SEC-DB-07 lint (P1-T06; DATABASE_SCHEMA 2.3 rule 1, TEST_STRATEGY RLS pattern).

The ONLY permitted way to set request/job context is ``SELECT set_config(name, :value, true)``
with bind parameters. This lint parses every module under ``backend/app`` and inspects the
string literals (docstrings excluded) for:
- ``set_config(...)`` whose third argument is not the literal ``true`` (session-level or
  caller-chosen scope);
- any ``SET`` statement (``SET``, ``SET LOCAL``, ``SET SESSION``), interpolated or not;
- any f-string that builds a ``SET`` or ``set_config`` statement (interpolated values).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[3] / "app"

_SET_CONFIG = re.compile(r"set_config\s*\((?P<args>[^()]*)\)", re.IGNORECASE)
_SET_STATEMENT = re.compile(r"(?:^|;)\s*SET\b", re.IGNORECASE)
_SET_LOCAL = re.compile(r"\bSET\s+(LOCAL|SESSION)\b", re.IGNORECASE)


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _sql_problems(sql: str, *, interpolated: bool) -> list[str]:
    problems = []
    for match in _SET_CONFIG.finditer(sql):
        args = [a.strip().lower() for a in match["args"].split(",")]
        if len(args) != 3 or args[2] != "true":
            problems.append("set_config without a literal true (transaction-local) scope")
        if interpolated:
            problems.append("set_config built with an f-string (use bind parameters)")
    if _SET_STATEMENT.search(sql) or _SET_LOCAL.search(sql):
        problems.append("SET statement (use SELECT set_config(:name, :value, true))")
    return problems


def lint_source(source: str, filename: str = "<string>") -> list[str]:
    tree = ast.parse(source, filename=filename)
    docstrings = _docstring_nodes(tree)
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            sql = "".join(
                v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{}"
                for v in node.values
            )
            interpolated = True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in docstrings:
                continue
            sql, interpolated = node.value, False
        else:
            continue
        findings += [
            f"{filename}:{node.lineno}: {p}" for p in _sql_problems(sql, interpolated=interpolated)
        ]
    return findings


def test_app_code_sets_context_only_with_transaction_local_set_config() -> None:
    files = sorted(APP_DIR.rglob("*.py"))
    assert files, "lint found no app modules"
    findings = [
        finding
        for path in files
        for finding in lint_source(path.read_text(encoding="utf-8"), str(path))
    ]
    assert findings == []


def test_the_permitted_form_is_used_by_the_db_module() -> None:
    db_source = (APP_DIR / "platform" / "db.py").read_text(encoding="utf-8")
    assert "SELECT set_config(:name, :value, true)" in db_source
    assert lint_source(db_source) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "text(\"SELECT set_config('app.user_id', :u, false)\")",
        "text('SELECT set_config(:n, :v, :is_local)')",
        "text('SELECT set_config(:n, :v)')",
        "conn.exec_driver_sql(f\"SET LOCAL app.user_id = '{uid}'\")",
        "conn.exec_driver_sql(\"SET app.user_id = 'x'\")",
        "conn.exec_driver_sql('select 1; set statement_timeout = 0')",
        "conn.exec_driver_sql('SET SESSION app.user_id TO DEFAULT')",
        "text(f\"SELECT set_config('app.user_id', '{uid}', true)\")",
    ],
)
def test_lint_flags_forbidden_forms(snippet: str) -> None:
    assert lint_source(snippet) != []


@pytest.mark.parametrize(
    "snippet",
    [
        "text('SELECT set_config(:name, :value, true)')",
        "text('SELECT set_config(:name, :value, TRUE)')",
        "text('UPDATE public.users SET profile_revision = profile_revision + 1')",
        "text('INSERT INTO t (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a = 2')",
        "def f():\n    '''Mentions SET LOCAL and set_config(x, y, false) in prose.'''\n",
    ],
)
def test_lint_accepts_permitted_forms(snippet: str) -> None:
    assert lint_source(snippet) == []
