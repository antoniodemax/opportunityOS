"""``python -m app.cli`` owner DB commands (create-invite, create-admin, gate-key) hardening:

- the owner-machine rule of the admin CLI (``OWNER_APP_ENVS``: APP_ENV unset, development or
  test) applies to them too; ``ingest-fixtures`` keeps its development/test-only rule;
- a database refusal (``create-admin`` on an existing email, unreachable database, ...) is a
  clean exit 2 with a neutral message: no traceback, no constraint DETAIL, no URL or value.
"""

from __future__ import annotations

import io

import pytest
from app import cli

from tests.conftest import strong_secret
from tests.integration.conftest import Db, add_user

STRONG_PW = "a long and unusual passphrase 42"


def _run(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", out)
    monkeypatch.setattr(cli.sys, "stderr", err)
    code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def owner_env(db: Db, monkeypatch: pytest.MonkeyPatch) -> Db:
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ADMIN_EMAIL_ALLOWLIST", "owner@example.test")
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": STRONG_PW)
    return db


def test_create_admin_on_an_existing_email_is_a_clean_refusal(
    owner_env: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_user(owner_env, email="owner@example.test")
    code, out, err = _run(["create-admin", "--email", "owner@example.test"], monkeypatch)
    assert code == 2
    assert out == ""
    assert err.startswith("error: ")
    assert "already" in err
    for leak in ("Traceback", "DETAIL", "Key (", "uq_", "owner@example.test", "postgresql"):
        assert leak not in err, leak
    assert owner_env.run("postgres", "SELECT count(*) FROM public.users") == [(1,)]
    assert owner_env.run(
        "postgres", "SELECT count(*) FROM public.audit_events WHERE action = 'admin.admin_created'"
    ) == [(0,)]


def test_database_errors_print_the_class_name_only(
    owner_env: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.engine import make_url

    bad = make_url(owner_env.url("app_migrator")).set(password="wrong-pw-marker")
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", bad.render_as_string(False))
    commands = (["create-invite"], ["gate-key", "rotate"], ["gate-key", "retire", "--key-id", "1"])
    for argv in commands:
        monkeypatch.setenv("LIMITER_PEPPER", strong_secret())
        code, out, err = _run(argv, monkeypatch)
        assert code == 2, argv
        assert out == ""
        assert "OperationalError" in err
        assert "wrong-pw-marker" not in err
        assert "postgresql" not in err
        assert "Traceback" not in err


@pytest.mark.parametrize("app_env", ["staging", "production", "unknown"])
@pytest.mark.parametrize(
    "argv",
    [
        ["create-invite"],
        ["create-admin", "--email", "owner@example.test"],
        ["gate-key", "rotate"],
        ["gate-key", "retire", "--key-id", "1"],
    ],
)
def test_owner_db_commands_refuse_a_runtime_app_env(
    owner_env: Db, monkeypatch: pytest.MonkeyPatch, app_env: str, argv: list[str]
) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("LIMITER_PEPPER", strong_secret())
    code, _out, err = _run(argv, monkeypatch)
    assert code == 2
    assert "APP_ENV" in err
    assert owner_env.run("postgres", "SELECT count(*) FROM public.registration_invites") == [(0,)]
    assert owner_env.run("postgres", "SELECT count(*) FROM public.gate_keys") == [(0,)]


def test_owner_db_commands_run_with_app_env_unset(
    owner_env: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("LIMITER_PEPPER", strong_secret())
    code, out, err = _run(["create-invite"], monkeypatch)
    assert code == 0, err
    assert "invite code" in out


@pytest.mark.parametrize(
    "argv",
    [
        ["create-invite"],
        ["create-admin", "--email", "owner@example.test"],
        ["gate-key", "rotate"],
        ["gate-key", "retire", "--key-id", "1"],
    ],
)
def test_owner_db_commands_refuse_the_runtime_database_url(
    owner_env: Db, monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    """Same rule as ``cli_admin.preflight``: DATABASE_URL set = the API/worker runtime."""
    monkeypatch.setenv("DATABASE_URL", owner_env.url("app_api"))
    monkeypatch.setenv("LIMITER_PEPPER", strong_secret())
    code, out, err = _run(argv, monkeypatch)
    assert code == 2
    assert out == ""
    assert "DATABASE_URL is set" in err
    assert "postgresql" not in err
    assert owner_env.run("postgres", "SELECT count(*) FROM public.registration_invites") == [(0,)]
    assert owner_env.run("postgres", "SELECT count(*) FROM public.gate_keys") == [(0,)]
    assert owner_env.run("postgres", "SELECT count(*) FROM public.users") == [(0,)]
