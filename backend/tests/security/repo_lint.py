"""AST lint: repository functions on user-owned models take ``scope: TenantScope``.

P1-T08 acceptance 4 (ADR 0004 item 1). A function in any ``repo.py`` references a user-owned
table when its body names a model class listed in ``registry.USER_OWNED`` or contains a string
literal naming one of those tables (raw SQL). Such a function must have a parameter named
``scope`` annotated ``TenantScope`` (bare or string annotation).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from app.platform.registry import USER_OWNED

APP_DIR = Path(__file__).resolve().parents[2] / "app"

_MODELS = frozenset(m for e in USER_OWNED.values() for m in e.models)
_TABLE_RE = re.compile(
    r"\b(?:public\.)?(" + "|".join(re.escape(n.split(".")[-1]) for n in USER_OWNED) + r")\b"
)


def _references_user_owned(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in ast.walk(func):
        if isinstance(node, ast.Name) and node.id in _MODELS:
            return True
        if isinstance(node, ast.Attribute) and node.attr in _MODELS:
            return True
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and _TABLE_RE.search(node.value)
        ):
            return True
    return False


def _has_scope(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = [*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs]
    for arg in args:
        if arg.arg != "scope" or arg.annotation is None:
            continue
        ann = arg.annotation
        if isinstance(ann, ast.Name) and ann.id == "TenantScope":
            return True
        if isinstance(ann, ast.Attribute) and ann.attr == "TenantScope":
            return True
        if isinstance(ann, ast.Constant) and ann.value == "TenantScope":
            return True
    return False


def lint_repo_file(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if _references_user_owned(node) and not _has_scope(node):
            problems.append(f"{path}:{node.lineno}: {node.name}")
    return problems


def lint_repo_modules(root: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted(root.rglob("repo.py")):
        problems.extend(lint_repo_file(path))
    return problems
