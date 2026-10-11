"""T06 acceptance (1) and (3): set_config(..., true) context, fail-closed, commit/rollback.

Everything runs as app_api or app_worker through ``app.platform.db`` (``create_db_engine``,
``transaction``), the same code path the API/worker session dependency will use.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from app.platform.db import (
    EarlyCommitError,
    create_db_engine,
    session_factory,
    set_context,
    transaction,
)
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from tests.conftest import DbCluster
from tests.migrations.conftest import connect

from spikes.rls_pooling.conftest import SpikeDb

COUNT = text("SELECT count(*) FROM public.notes")
OWNERS = text("SELECT DISTINCT user_id FROM public.notes")
CTX = text("SELECT current_setting('app.user_id', true)")
PID = text("SELECT pg_backend_pid()")


def _sqlstate(exc: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(exc.value.orig, "sqlstate", None)


@pytest.fixture(params=["app_api", "app_worker"])
def role(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def engine(db_cluster: DbCluster, spike_db: SpikeDb, role: str) -> Iterator[Engine]:
    eng = create_db_engine(db_cluster.url(role, spike_db.name))
    yield eng
    eng.dispose()


@pytest.fixture
def api_engine(db_cluster: DbCluster, spike_db: SpikeDb) -> Iterator[Engine]:
    eng = create_db_engine(db_cluster.url("app_api", spike_db.name), pool_size=1, max_overflow=0)
    yield eng
    eng.dispose()


# --- (1) zero rows unset, only the caller's rows when set in the same transaction -------------


@pytest.mark.sec("SEC-TEN-04")
def test_unset_context_returns_zero_rows(engine: Engine) -> None:
    with transaction(session_factory(engine)) as s:
        assert s.execute(CTX).scalar_one() in (None, "")
        assert s.execute(COUNT).scalar_one() == 0
        assert s.execute(text("SELECT count(*) FROM public.users")).scalar_one() == 0


@pytest.mark.sec("SEC-TEN-04")
def test_context_shows_only_the_callers_rows(engine: Engine, spike_db: SpikeDb) -> None:
    factory = session_factory(engine)
    for user in spike_db.users:
        with transaction(factory, user_id=user.id) as s:
            assert s.execute(COUNT).scalar_one() == user.n_notes
            assert list(s.execute(OWNERS).scalars()) == [user.id]
            assert list(s.execute(text("SELECT id FROM public.users")).scalars()) == [user.id]


@pytest.mark.sec("SEC-TEN-04")
def test_empty_context_fails_closed(engine: Engine) -> None:
    with transaction(session_factory(engine)) as s:
        s.execute(text("SELECT set_config('app.user_id', '', true)"))
        assert s.execute(COUNT).scalar_one() == 0


@pytest.mark.sec("SEC-TEN-04")
@pytest.mark.parametrize("value", ["not-a-uuid", "   "])
def test_malformed_context_raises_instead_of_matching(engine: Engine, value: str) -> None:
    """A non-UUID value cannot match anything: the policy cast raises (22P02), fail closed."""
    with pytest.raises(DBAPIError) as exc, transaction(session_factory(engine)) as s:  # noqa: PT012
        s.execute(text("SELECT set_config('app.user_id', :v, true)"), {"v": value})
        s.execute(COUNT)
    assert _sqlstate(exc) == "22P02"


@pytest.mark.sec("SEC-TEN-04")
def test_cross_user_writes_affect_nothing_and_inserts_are_refused(
    api_engine: Engine, spike_db: SpikeDb
) -> None:
    alice, bob = spike_db.users[1], spike_db.users[2]
    factory = session_factory(api_engine)
    with transaction(factory, user_id=bob.id) as s:
        updated = s.execute(
            text("UPDATE public.notes SET body = 'pwned' WHERE user_id = :a"), {"a": alice.id}
        )
        deleted = s.execute(text("DELETE FROM public.notes WHERE user_id = :a"), {"a": alice.id})
        assert (updated.rowcount, deleted.rowcount) == (0, 0)  # type: ignore[attr-defined]
    with pytest.raises(DBAPIError) as exc, transaction(factory, user_id=bob.id) as s:
        s.execute(
            text("INSERT INTO public.notes (id, user_id, body) VALUES (:i, :a, 'x')"),
            {"i": uuid.uuid4(), "a": alice.id},
        )
    assert _sqlstate(exc) == "42501"  # WITH CHECK
    with pytest.raises(DBAPIError) as exc, transaction(factory, user_id=bob.id) as s:
        s.execute(  # moving one's own row to another user is refused by WITH CHECK too
            text("UPDATE public.notes SET user_id = :a WHERE user_id = :b"),
            {"a": alice.id, "b": bob.id},
        )
    assert _sqlstate(exc) == "42501"
    with transaction(factory, user_id=alice.id) as s:
        assert s.execute(COUNT).scalar_one() == alice.n_notes


@pytest.mark.sec("SEC-TEN-04")
def test_insert_without_context_is_refused(api_engine: Engine, spike_db: SpikeDb) -> None:
    with pytest.raises(DBAPIError) as exc, transaction(session_factory(api_engine)) as s:
        s.execute(
            text("INSERT INTO public.notes (id, user_id, body) VALUES (:i, :u, 'x')"),
            {"i": uuid.uuid4(), "u": spike_db.users[0].id},
        )
    assert _sqlstate(exc) == "42501"


def test_finding_force_rls_applies_to_the_table_owner(
    db_cluster: DbCluster, spike_db: SpikeDb
) -> None:
    """FINDING for DATABASE_SCHEMA 2.1: with FORCE ROW LEVEL SECURITY the OWNER (app_migrator)
    is subject to the policy too; it does NOT 'bypass RLS as owner' (it is NOBYPASSRLS). The
    owner CLI / data migrations must set app.user_id (or use a definer/owner policy)."""
    with connect(db_cluster, "app_migrator", spike_db.name) as conn, conn.begin():
        owner = conn.execute(
            text(
                "SELECT pg_get_userbyid(relowner) FROM pg_class "
                "WHERE oid = 'public.notes'::regclass"
            )
        ).scalar_one()
        assert owner == "app_migrator"
        assert conn.execute(COUNT).scalar_one() == 0
        user = spike_db.users[3]
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user.id)})
        assert conn.execute(COUNT).scalar_one() == user.n_notes


# --- (3) mid-request COMMIT, ROLLBACK and COMMIT leave nothing on the pooled connection --------


@pytest.mark.sec("SEC-DB-07")
def test_early_commit_inside_transaction_is_refused_and_rolled_back(
    api_engine: Engine, spike_db: SpikeDb
) -> None:
    user = spike_db.users[4]
    marker = f"early-commit-{uuid.uuid4()}"
    factory = session_factory(api_engine)
    with pytest.raises(EarlyCommitError), transaction(factory, user_id=user.id) as s:  # noqa: PT012
        s.execute(
            text("INSERT INTO public.notes (id, user_id, body) VALUES (:i, :u, :b)"),
            {"i": uuid.uuid4(), "u": user.id, "b": marker},
        )
        s.commit()
    with transaction(factory, user_id=user.id) as s:  # the unit was rolled back
        assert (
            s.execute(
                text("SELECT count(*) FROM public.notes WHERE body = :b"), {"b": marker}
            ).scalar_one()
            == 0
        )


@pytest.mark.sec("SEC-DB-07")
def test_statements_after_a_raw_commit_run_without_the_old_context(
    api_engine: Engine, spike_db: SpikeDb
) -> None:
    """Without the transaction() guard (a plain Session), a mid-request COMMIT ends the context:
    later statements see no rows and writes are refused (fail closed, DATABASE_SCHEMA 2.3 4a)."""
    user = spike_db.users[5]
    with Session(api_engine) as s:
        set_context(s, "app.user_id", user.id)
        assert s.execute(COUNT).scalar_one() == user.n_notes
        s.commit()  # mid-request commit
        assert s.execute(CTX).scalar_one() in (None, "")
        assert s.execute(COUNT).scalar_one() == 0
        with pytest.raises(DBAPIError) as exc:
            s.execute(
                text("INSERT INTO public.notes (id, user_id, body) VALUES (:i, :u, 'x')"),
                {"i": uuid.uuid4(), "u": user.id},
            )
        assert _sqlstate(exc) == "42501"
        s.rollback()


@pytest.mark.sec("SEC-TEN-04")
@pytest.mark.parametrize("ending", ["commit", "rollback", "exception"])
def test_connection_returned_to_pool_carries_no_context(
    api_engine: Engine, spike_db: SpikeDb, ending: str
) -> None:
    """Size-1 pool: the next checkout is the SAME backend (pid), and it has no app.user_id."""
    user = spike_db.users[6]
    factory = session_factory(api_engine)
    with Session(api_engine) as s:
        set_context(s, "app.user_id", user.id)
        pid = s.execute(PID).scalar_one()
        assert s.execute(COUNT).scalar_one() == user.n_notes
        if ending == "commit":
            s.commit()
        elif ending == "rollback":
            s.rollback()
        # "exception": the Session is closed with the transaction still open
    with transaction(factory) as s:
        assert s.execute(PID).scalar_one() == pid
        assert s.execute(CTX).scalar_one() in (None, "")
        assert s.execute(COUNT).scalar_one() == 0


@pytest.mark.sec("SEC-TEN-04")
def test_two_users_alternating_on_one_pooled_connection(
    api_engine: Engine, spike_db: SpikeDb
) -> None:
    """DATABASE_SCHEMA 2.3 4(c): interleaved requests on a size-1 pool never see each other."""
    a, b = spike_db.users[7], spike_db.users[8]
    factory = session_factory(api_engine)
    pids = set()
    for _ in range(25):
        for user in (a, b):
            with transaction(factory, user_id=user.id) as s:
                pids.add(s.execute(PID).scalar_one())
                assert list(s.execute(OWNERS).scalars()) == [user.id]
                assert s.execute(COUNT).scalar_one() == user.n_notes
            with transaction(factory) as s:  # an anonymous request in between
                assert s.execute(COUNT).scalar_one() == 0
    assert len(pids) == 1
