"""Pooled-connection reset and transaction-local context (SEC-DB-27; DATABASE_SCHEMA 2.3).

A size-1 pool (as app_api and as app_worker) guarantees the same server session is reused;
``pg_backend_pid()`` proves it. A session-level SET of the user-context logging setting, a
session statement_timeout and a session set_config must not survive check-in. A negative
control on a plain SQLAlchemy engine (rollback-only reset) shows the same probe DOES see the
values survive, so the test is sensitive to a missing reset.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from app.platform.db import create_db_engine, session_factory, transaction
from sqlalchemy import Engine, create_engine, text

from tests.conftest import DbCluster


class LeftMidTransaction(Exception):
    pass


ROLE_DEFAULT_TIMEOUT = {"app_api": "15s", "app_worker": "2min"}  # SHOW normalizes 120s


def _poison(engine: Engine) -> int:
    with engine.connect() as conn:
        pid = int(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
        conn.exec_driver_sql("SET log_parameter_max_length_on_error = -1")
        conn.exec_driver_sql("SET statement_timeout = '1h'")
        conn.execute(text("SELECT set_config('app.user_id', :u, false)"), {"u": str(uuid.uuid4())})
        conn.commit()  # session-level: these now persist on the server session
        assert conn.exec_driver_sql("SHOW log_parameter_max_length_on_error").scalar_one() == "-1"
    return pid


def _observe(engine: Engine) -> tuple[int, str, str, str | None]:
    with engine.connect() as conn:
        return (
            int(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()),
            conn.exec_driver_sql("SHOW log_parameter_max_length_on_error").scalar_one(),
            conn.exec_driver_sql("SHOW statement_timeout").scalar_one(),
            conn.exec_driver_sql("SELECT current_setting('app.user_id', true)").scalar_one(),
        )


@pytest.fixture(params=["app_api", "app_worker"])
def role(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def app_engine(db_cluster: DbCluster, migrated_db: str, role: str) -> Iterator[Engine]:
    engine = create_db_engine(db_cluster.url(role, migrated_db), pool_size=1, max_overflow=0)
    yield engine
    engine.dispose()


@pytest.mark.sec("SEC-DB-27")
def test_session_settings_do_not_survive_checkin(app_engine: Engine, role: str) -> None:
    pid = _poison(app_engine)
    again_pid, on_error, timeout, user_id = _observe(app_engine)
    assert again_pid == pid  # same server session, reused from the size-1 pool
    assert on_error == "0"  # role pin restored
    assert timeout == ROLE_DEFAULT_TIMEOUT[role]
    assert user_id in (None, "")


@pytest.mark.sec("SEC-DB-27")
def test_negative_control_without_reset_values_survive(
    db_cluster: DbCluster, migrated_db: str, role: str
) -> None:
    plain = create_engine(db_cluster.url(role, migrated_db), pool_size=1, max_overflow=0)
    try:
        pid = _poison(plain)
        again_pid, on_error, timeout, user_id = _observe(plain)
    finally:
        plain.dispose()
    assert again_pid == pid
    assert (on_error, timeout) == ("-1", "1h")
    assert user_id not in (None, "")


@pytest.mark.sec("SEC-DB-27")
def test_reset_after_failed_transaction(app_engine: Engine) -> None:
    def leave_mid_transaction() -> int:
        with app_engine.connect() as conn:
            pid = int(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
            conn.exec_driver_sql("SET log_parameter_max_length_on_error = -1")
            conn.commit()
            conn.exec_driver_sql("SELECT 1")  # open transaction, then an exception
            raise LeftMidTransaction(pid)

    with pytest.raises(LeftMidTransaction) as exc:
        leave_mid_transaction()
    again_pid, on_error, _, _ = _observe(app_engine)
    assert again_pid == exc.value.args[0]
    assert on_error == "0"


@pytest.mark.sec("SEC-DB-07")
def test_transaction_context_is_transaction_local(app_engine: Engine) -> None:
    factory = session_factory(app_engine)
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    with transaction(factory, user_id=user_id, session_id=session_id) as session:
        assert session.execute(text("SELECT current_setting('app.user_id')")).scalar_one() == str(
            user_id
        )
        assert session.execute(
            text("SELECT current_setting('app.session_id')")
        ).scalar_one() == str(session_id)
        pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
    with transaction(factory) as session:
        assert session.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
        assert session.execute(
            text("SELECT current_setting('app.user_id', true)")
        ).scalar_one() in (None, "")


@pytest.mark.sec("SEC-DB-07")
def test_transaction_rolls_back_on_error_and_clears_context(app_engine: Engine) -> None:
    factory = session_factory(app_engine)
    with pytest.raises(RuntimeError), transaction(factory, user_id=uuid.uuid4()):
        raise RuntimeError
    with transaction(factory) as session:
        assert session.execute(
            text("SELECT current_setting('app.user_id', true)")
        ).scalar_one() in (None, "")


def test_set_context_rejects_unknown_setting(app_engine: Engine) -> None:
    from app.platform.db import set_context

    factory = session_factory(app_engine)
    with pytest.raises(ValueError, match="unknown context setting"), transaction(factory) as s:
        set_context(s, "log_parameter_max_length_on_error", "-1")
