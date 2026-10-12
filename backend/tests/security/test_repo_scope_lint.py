"""Repository scope lint (P1-T08 acceptance 4; ADR 0004 item 1, ARCHITECTURE 6.6).

Every function in any ``repo.py`` under ``backend/app`` that references a user-owned model or
table (``registry.USER_OWNED``) must take a ``scope: TenantScope`` parameter.
"""

from __future__ import annotations

from pathlib import Path

from tests.security.repo_lint import APP_DIR, lint_repo_file, lint_repo_modules

_VIOLATING = """
from sqlalchemy import select, text
from app.identity.models import User


def get_user(session, user_id):
    return session.execute(select(User).where(User.id == user_id)).first()


def principal(session, uid):
    return session.execute(text("SELECT * FROM public.audit_principals WHERE user_id = :u"))


async def wrong_annotation(session, scope: object, user_id):
    return select(User)


def helper_without_models(session):
    return session.execute(text("SELECT 1"))
"""

_COMPLIANT = """
from sqlalchemy import select
from app.identity.models import User
from app.platform.tenancy import TenantScope, owned_by


def get_user(session, scope: TenantScope):
    return session.execute(select(User).where(owned_by(User.id, scope))).first()


async def get_user_async(session, *, scope: "TenantScope"):
    return select(User)
"""


def test_every_repo_function_on_user_owned_models_takes_a_scope() -> None:
    assert APP_DIR.is_dir()
    assert lint_repo_modules(APP_DIR) == []


def test_lint_fires_on_a_violating_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo.py"
    repo.write_text(_VIOLATING, encoding="utf-8")
    problems = lint_repo_file(repo)
    names = sorted(p.split(":")[-1].strip() for p in problems)
    assert names == ["get_user", "principal", "wrong_annotation"]


def test_lint_walks_nested_repo_modules(tmp_path: Path) -> None:
    pkg = tmp_path / "identity"
    pkg.mkdir()
    (pkg / "repo.py").write_text(_VIOLATING, encoding="utf-8")
    (pkg / "service.py").write_text(_VIOLATING, encoding="utf-8")  # only repo.py is linted
    assert len(lint_repo_modules(tmp_path)) == 3


def test_lint_accepts_a_compliant_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo.py"
    repo.write_text(_COMPLIANT, encoding="utf-8")
    assert lint_repo_file(repo) == []
