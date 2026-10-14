"""Security boundaries of the owner-CLI admin path (P1-T22A; SEC-ADM-05, SEC-DB-09, SEC-DB-14).

- the 0008 ``cli_*`` definers are executable by ``app_migrator`` only (never ``app_api``,
  ``app_worker`` or PUBLIC): suspend/unsuspend, takedown, retry etc. stay CLI-only;
- ``admin_job_reports_v`` is ``security_invoker`` and unreadable by the app roles;
- ``python -m app.cli`` admin subcommands refuse the API/worker runtime environment, a missing
  or non-migrator ``MIGRATOR_DATABASE_URL``, unconfirmed runs, and never echo a URL or secret.
"""

from __future__ import annotations

import io
import uuid

import pytest
from app import cli
from app.cli_admin import CLI_DEFINERS
from sqlalchemy.exc import ProgrammingError

from tests.integration.cli_admin.conftest import audit_rows
from tests.integration.conftest import Db, add_user
from tests.integration.ingest.helpers import enable_jobicy
from tests.migrations.schema_assertions import views_without_security_invoker


@pytest.mark.sec("SEC-DB-14")
@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_app_roles_cannot_execute_any_cli_definer(db: Db, role: str) -> None:
    for signature in CLI_DEFINERS:
        rows = db.run(
            "postgres",
            "SELECT has_function_privilege(:r, CAST(:f AS regprocedure), 'EXECUTE'), "
            "has_function_privilege('app_migrator', CAST(:f AS regprocedure), 'EXECUTE')",
            r=role,
            f=signature,
        )
        assert rows == [(False, True)], signature
    with pytest.raises(ProgrammingError, match="permission denied"):
        db.run(role, "SELECT * FROM public.cli_user_revoke_sessions('x@example.test')")


@pytest.mark.sec("SEC-ADM-01")
@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_admin_reports_view_is_invoker_and_unreadable_by_app_roles(db: Db, role: str) -> None:
    with db.conn("app_migrator") as conn:
        assert views_without_security_invoker(conn) == []
    with pytest.raises(ProgrammingError, match="permission denied"):
        db.run(role, "SELECT * FROM public.admin_job_reports_v")


def _run_main(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", out)
    monkeypatch.setattr(cli.sys, "stderr", err)
    code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def test_main_runs_a_command_prints_the_audit_id_and_no_url(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable_jobicy(db)
    url = db.url("app_migrator")
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", url)
    code, out, err = _run_main(
        ["source", "disable", "--source", "jobicy", "--reason", "kill_switch", "--yes"],
        monkeypatch,
    )
    assert code == 0, err
    (row,) = audit_rows(db, "admin.source_disabled")
    assert str(row[0]) in out
    password = url.split(":")[2].split("@")[0]
    for text_out in (out, err):
        assert "postgresql" not in text_out
        assert password not in text_out


def test_main_refuses_the_api_or_worker_runtime(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    for role in ("app_api", "app_worker"):
        monkeypatch.setenv("DATABASE_URL", db.url(role))
        code, _out, err = _run_main(
            ["source", "disable", "--source", "jobicy", "--reason", "kill_switch", "--yes"],
            monkeypatch,
        )
        assert code == 2
        assert "runtime" in err
        assert "postgresql" not in err
    assert audit_rows(db, "admin.source_disabled") == []


def test_main_refuses_missing_or_non_migrator_url(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["user", "revoke-sessions", "--email", "x@example.test", "--yes"]
    code, _out, err = _run_main(argv, monkeypatch)
    assert code == 2
    assert "MIGRATOR_DATABASE_URL" in err
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_api"))
    code, _out, err = _run_main(argv, monkeypatch)
    assert code == 2
    assert "app_migrator" in err
    assert "postgresql" not in err


def test_main_requires_confirmation(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    uid, _ = add_user(db, verified=True, email="confirm@example.test")
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    argv = ["user", "suspend", "--email", "confirm@example.test"]
    # non-interactive without --yes: refused before touching the database
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(""))
    code, _out, err = _run_main(argv, monkeypatch)
    assert code == 2
    assert "--yes" in err
    # interactive, answered "no": nothing changes
    tty = io.StringIO("no\n")
    tty.isatty = lambda: True  # type: ignore[method-assign]
    monkeypatch.setattr(cli.sys, "stdin", tty)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "no")
    code, _out, err = _run_main(argv, monkeypatch)
    assert code == 2
    assert "not confirmed" in err
    status = db.run("postgres", "SELECT status FROM public.users WHERE id = :u", u=uid)
    assert status == [("active",)]
    # answered "yes": applied
    monkeypatch.setattr("builtins.input", lambda _prompt="": "yes")
    code, _out, err = _run_main(argv, monkeypatch)
    assert code == 0, err
    status = db.run("postgres", "SELECT status FROM public.users WHERE id = :u", u=uid)
    assert status == [("suspended",)]


def test_main_rejects_malformed_ids_without_a_traceback(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    with pytest.raises(SystemExit) as info:  # argparse type error: exit 2, usage on stderr
        _run_main(["job", "takedown", "--job", "not-a-uuid", "--reason", "x", "--yes"], monkeypatch)
    assert info.value.code == 2
    code, _out, err = _run_main(
        ["deletion", "cancel", "--request", str(uuid.uuid4()), "--yes"], monkeypatch
    )
    assert code == 2
    assert "no such deletion request" in err
