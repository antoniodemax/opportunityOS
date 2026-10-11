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
from app.platform.db import EarlyCommitError, create_db_engine, session_factory, transaction
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from tests.conftest import DbCluster
from tests.migrations.conftest import connect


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


# --- Session state beyond GUCs (RG1 review M1): RESET ALL alone leaves these behind ------------


@pytest.fixture
def probe_sequence(db_cluster: DbCluster, migrated_db: str) -> str:
    with connect(db_cluster, "app_migrator", migrated_db) as conn, conn.begin():
        conn.exec_driver_sql("CREATE SEQUENCE public.reset_probe_seq")
        conn.exec_driver_sql(
            "GRANT USAGE ON SEQUENCE public.reset_probe_seq TO app_api, app_worker"
        )
        conn.exec_driver_sql("CREATE TABLE public.reset_probe_rows (v text)")
        conn.exec_driver_sql("INSERT INTO public.reset_probe_rows VALUES ('row-read-under-user-a')")
        conn.exec_driver_sql("GRANT SELECT ON public.reset_probe_rows TO app_api, app_worker")
    return "public.reset_probe_seq"


def _poison_session_state(engine: Engine, sequence: str) -> int:
    with engine.connect() as conn:
        pid = int(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
        conn.exec_driver_sql("SELECT pg_advisory_lock(424242)")
        conn.exec_driver_sql("LISTEN reset_probe_channel")
        conn.exec_driver_sql(
            "DECLARE held CURSOR WITH HOLD FOR SELECT v FROM public.reset_probe_rows"
        )
        conn.exec_driver_sql("PREPARE probe_stmt AS SELECT 1")
        conn.execute(text("SELECT nextval(CAST(:s AS regclass))"), {"s": sequence})
        conn.commit()
    return pid


def _observe_session_state(engine: Engine, sequence: str) -> dict[str, object]:
    with engine.connect() as conn:
        state: dict[str, object] = {
            "pid": int(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()),
            "advisory_locks": conn.exec_driver_sql(
                "SELECT count(*) FROM pg_locks "
                "WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
            ).scalar_one(),
            "listening": list(conn.exec_driver_sql("SELECT pg_listening_channels()").scalars()),
            "held_cursors": list(
                conn.exec_driver_sql("SELECT name FROM pg_cursors WHERE is_holdable").scalars()
            ),
            "sql_prepared": list(
                conn.exec_driver_sql(
                    "SELECT name FROM pg_prepared_statements WHERE from_sql"
                ).scalars()
            ),
        }
        conn.rollback()
        try:
            with conn.begin():
                state["currval"] = conn.execute(
                    text("SELECT currval(CAST(:s AS regclass))"), {"s": sequence}
                ).scalar_one()
        except DBAPIError as exc:  # 55000: currval not yet defined in this session
            state["currval"] = getattr(exc.orig, "sqlstate", "error")
        return state


@pytest.mark.sec("SEC-DB-27")
def test_session_state_does_not_survive_checkin(app_engine: Engine, probe_sequence: str) -> None:
    pid = _poison_session_state(app_engine, probe_sequence)
    state = _observe_session_state(app_engine, probe_sequence)
    assert state == {
        "pid": pid,  # same server session, reused from the size-1 pool
        "advisory_locks": 0,
        "listening": [],
        "held_cursors": [],
        "sql_prepared": [],
        "currval": "55000",
    }


@pytest.mark.sec("SEC-DB-27")
def test_negative_control_session_state_survives_without_reset(
    db_cluster: DbCluster, migrated_db: str, role: str, probe_sequence: str
) -> None:
    plain = create_engine(db_cluster.url(role, migrated_db), pool_size=1, max_overflow=0)
    try:
        pid = _poison_session_state(plain, probe_sequence)
        state = _observe_session_state(plain, probe_sequence)
    finally:
        plain.dispose()
    assert state == {
        "pid": pid,
        "advisory_locks": 1,
        "listening": ["reset_probe_channel"],
        "held_cursors": ["held"],
        "sql_prepared": ["probe_stmt"],
        "currval": 1,
    }


@pytest.mark.sec("SEC-DB-27")
def test_no_auto_prepared_statements_on_runtime_connections(app_engine: Engine) -> None:
    """Regression guard (policy since P1-T06): the runtime engine never auto-prepares, so the
    DISCARD ALL reset cannot leave psycopg's statement cache stale (see
    test_repeated_statements_work_across_committed_checkouts) and a transaction-mode pooler
    sees no named statements. Replaces the T03 guard that asserted the opposite: that guard
    only exercised the rolled-back path, where psycopg's rollback() clears its cache."""
    for _ in range(3):
        with app_engine.connect() as conn:
            for _ in range(8):  # beyond psycopg's default prepare_threshold (5)
                assert conn.execute(text("SELECT CAST(:x AS int) + 1"), {"x": 1}).scalar_one() == 2
            auto_prepared = conn.exec_driver_sql(
                "SELECT count(*) FROM pg_prepared_statements WHERE NOT from_sql"
            ).scalar_one()
            assert auto_prepared == 0


@pytest.mark.sec("SEC-DB-27")
def test_repeated_statements_work_across_committed_checkouts(app_engine: Engine) -> None:
    """P1-T06 finding: on the COMMIT path the connection is idle at check-in, so psycopg's
    rollback() returns early without clearing its prepared-statement cache, and DISCARD ALL
    clears that cache only the first time psycopg sees the query text on a connection. The
    cache then names statements the server has dropped: 26000 on the next checkout, and the
    reset itself fails once DISCARD ALL is auto-prepared (connection invalidated).
    Trigger: a reset with nothing prepared (DISCARD ALL stays in psycopg's counts), then a
    checkout that auto-prepares; also 6+ light checkouts (DISCARD ALL itself is prepared)."""
    factory = session_factory(app_engine)
    pids = set()
    for checkout in range(12):
        repeats = 8 if checkout in (1, 2, 3, 10, 11) else 1  # light and heavy checkouts
        with transaction(factory) as session:  # commits: idle at check-in
            pids.add(session.execute(text("SELECT pg_backend_pid()")).scalar_one())
            for _ in range(repeats):  # 8 > psycopg's default prepare_threshold (5)
                assert (
                    session.execute(
                        text("SELECT CAST(:x AS int) + 1"), {"x": checkout}
                    ).scalar_one()
                    == checkout + 1
                )
    assert len(pids) == 1  # one backend throughout: the reset never invalidated it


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


def _context_on(conn: Connection) -> str | None:
    value = conn.exec_driver_sql("SELECT current_setting('app.user_id', true)").scalar_one()
    conn.rollback()  # end the read's autobegun transaction; still the same connection
    return value


@pytest.mark.sec("SEC-DB-07")
def test_transaction_context_is_transaction_local(app_engine: Engine) -> None:
    """Checked on the SAME connection before check-in, so the pool reset cannot mask a
    session-level set_config(..., false) (RG1 review M2)."""
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    with app_engine.connect() as conn:
        factory = sessionmaker(bind=conn)
        with transaction(factory, user_id=user_id, session_id=session_id) as session:
            assert session.execute(
                text("SELECT current_setting('app.user_id')")
            ).scalar_one() == str(user_id)
            assert session.execute(
                text("SELECT current_setting('app.session_id')")
            ).scalar_one() == str(session_id)
        assert not conn.in_transaction()  # transaction() committed
        assert _context_on(conn) in (None, "")


@pytest.mark.sec("SEC-DB-07")
def test_transaction_rolls_back_on_error_and_clears_context(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        factory = sessionmaker(bind=conn)
        with pytest.raises(RuntimeError), transaction(factory, user_id=uuid.uuid4()):
            raise RuntimeError
        assert _context_on(conn) in (None, "")


@pytest.mark.sec("SEC-DB-07")
def test_negative_control_session_level_set_config_survives_commit(app_engine: Engine) -> None:
    """The same probe sees a session-level value survive, so the checks above are sensitive."""
    user_id = str(uuid.uuid4())
    with app_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("SELECT set_config('app.user_id', :u, false)"), {"u": user_id})
        assert _context_on(conn) == user_id


@pytest.mark.sec("SEC-DB-07")
def test_commit_inside_transaction_is_refused(app_engine: Engine) -> None:
    """An early commit() would end the context mid-unit-of-work; it must fail closed."""
    with app_engine.connect() as conn:
        factory = sessionmaker(bind=conn)
        with (
            pytest.raises(EarlyCommitError),
            transaction(factory, user_id=uuid.uuid4()) as session,
        ):
            session.commit()
        assert not conn.in_transaction()
        assert _context_on(conn) in (None, "")


def test_set_context_rejects_unknown_setting(app_engine: Engine) -> None:
    from app.platform.db import set_context

    factory = session_factory(app_engine)
    with pytest.raises(ValueError, match="unknown context setting"), transaction(factory) as s:
        set_context(s, "log_parameter_max_length_on_error", "-1")
