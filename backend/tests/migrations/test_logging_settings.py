"""Postgres server logging hardening (SEC-DB-24; DATABASE_SCHEMA 2.1 logging bullet).

1. SHOW as app_api and as app_worker returns the hardened values.
2. pg_settings.context is recorded and asserted (which settings a session could change).
3. App roles cannot change the superuser-context settings.
4. Log probe: a unique and a CHECK violation with bound marker values, and a slow statement
   with a bound marker, leave no marker, DETAIL, STATEMENT or parameters line in the server
   log, while the primary error line (positive control) IS found, proving the right log was
   read. A forced failing proof-checked call is added when ctx_verify exists (P1-T10).
"""

from __future__ import annotations

import os
import shlex
import subprocess
import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.conftest import REPO_ROOT, DbCluster
from tests.migrations.conftest import connect
from tests.migrations.schema_assertions import APP_ROLES

pytestmark = pytest.mark.sec("SEC-DB-24")

HARDENED = {
    "log_parameter_max_length": "0",
    "log_parameter_max_length_on_error": "0",
    "log_statement": "none",
    "log_error_verbosity": "terse",
    "log_min_error_statement": "panic",
    "log_min_duration_statement": "-1",
    "log_duration": "off",
}

# pg_settings.context recorded in P1-T03 (PostgreSQL 17.11); docs/PROGRESS.md "T03 evidence".
EXPECTED_CONTEXT = {
    "log_parameter_max_length": "superuser",
    "log_parameter_max_length_on_error": "user",
    "log_statement": "superuser",
    "log_error_verbosity": "superuser",
    "log_min_error_statement": "superuser",
    "log_min_duration_statement": "superuser",
    "log_duration": "superuser",
}


@pytest.mark.parametrize("role", APP_ROLES)
def test_show_hardened_values_as_app_role(
    db_cluster: DbCluster, migrated_db: str, role: str
) -> None:
    with connect(db_cluster, role, migrated_db) as conn:
        assert conn.exec_driver_sql("SELECT current_user").scalar_one() == role
        shown = {name: conn.exec_driver_sql(f"SHOW {name}").scalar_one() for name in HARDENED}
    assert shown == HARDENED


def test_pg_settings_context(db_cluster: DbCluster, migrated_db: str) -> None:
    with connect(db_cluster, "app_api", migrated_db) as conn:
        rows = conn.execute(
            text("SELECT name, context FROM pg_settings WHERE name = ANY(:names)"),
            {"names": list(EXPECTED_CONTEXT)},
        ).all()
    assert dict(rows) == EXPECTED_CONTEXT  # type: ignore[arg-type]


@pytest.mark.parametrize("role", APP_ROLES)
@pytest.mark.parametrize(
    "setting",
    [n for n, ctx in EXPECTED_CONTEXT.items() if ctx == "superuser"],
)
def test_app_role_cannot_change_superuser_settings(
    db_cluster: DbCluster, migrated_db: str, role: str, setting: str
) -> None:
    with connect(db_cluster, role, migrated_db) as conn, pytest.raises(DBAPIError) as exc:
        conn.exec_driver_sql(f"SET {setting} = DEFAULT")
    assert getattr(exc.value.orig, "sqlstate", None) == "42501"


# --- Log probe ---------------------------------------------------------------------------------


def _log_command(since: int) -> list[str]:
    custom = os.environ.get("TEST_DB_LOGS_CMD")
    if custom:
        return [*shlex.split(custom), "--since", str(since)]
    return [
        "docker",
        "compose",
        "-f",
        str(REPO_ROOT / "compose.yaml"),
        "logs",
        "--no-log-prefix",
        "--since",
        str(since),
        "db",
    ]


def _read_log(since: int) -> str:
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv or operator-provided override
            _log_command(since), capture_output=True, text=True, timeout=30, check=False
        )
    except FileNotFoundError:
        pytest.skip("BLOCKED: docker CLI not available to read the db server log")
    if result.returncode != 0:
        pytest.skip("BLOCKED: cannot read db server log (set TEST_DB_LOGS_CMD)")
    return result.stdout + result.stderr


def test_log_probe_no_bound_values_in_server_log(db_cluster: DbCluster, migrated_db: str) -> None:
    token = uuid.uuid4().hex[:10]
    table = f"log_probe_{token}"
    unique_marker = f"UNIQUE_MARKER_{token}"
    check_marker = f"CHECK_MARKER_{token}"
    slow_marker = f"SLOW_MARKER_{token}"
    since = int(time.time()) - 1

    with connect(db_cluster, "app_migrator", migrated_db) as conn, conn.begin():
        conn.exec_driver_sql(
            f"CREATE TABLE public.{table} (email text CONSTRAINT {table}_email_key UNIQUE, "
            f"n int CONSTRAINT {table}_n_check CHECK (n > 0))"
        )
        conn.exec_driver_sql(f"GRANT SELECT, INSERT ON public.{table} TO app_api")

    with connect(db_cluster, "app_api", migrated_db) as conn:
        insert = text(f"INSERT INTO public.{table} (email, n) VALUES (:e, :n)")  # noqa: S608
        with conn.begin():
            conn.execute(insert, {"e": unique_marker, "n": 1})
        with pytest.raises(IntegrityError), conn.begin():
            conn.execute(insert, {"e": unique_marker, "n": 1})
        with pytest.raises(IntegrityError), conn.begin():
            conn.execute(insert, {"e": check_marker, "n": -1})
        with conn.begin():
            conn.execute(text("SELECT pg_sleep(0.2), CAST(:m AS text)"), {"m": slow_marker})

    log = ""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        log = _read_log(since)
        if f"{table}_n_check" in log:
            break
        time.sleep(0.5)

    # Positive control: the primary error lines are there, so this is the right log.
    assert f'duplicate key value violates unique constraint "{table}_email_key"' in log
    assert f'violates check constraint "{table}_n_check"' in log
    # The control: no bound value, no DETAIL/STATEMENT/parameters line for this probe.
    for marker in (unique_marker, check_marker, slow_marker):
        assert marker not in log
    probe_lines = [line for line in log.splitlines() if token in line or "DETAIL" in line]
    assert not [line for line in probe_lines if "DETAIL" in line or "STATEMENT" in line]
    assert "parameters:" not in log
    assert db_cluster.passwords["app_api"] + "@" not in log
