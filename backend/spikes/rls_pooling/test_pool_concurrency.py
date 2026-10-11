"""T06 acceptance (2): no leakage across concurrent users on pooled connections.

A. The API's own pool (``create_db_engine``: QueuePool sized like production, 5 + 5 overflow,
   DISCARD ALL reset on check-in) and a size-1 pool, driven by many threads with many users.
B. A PgBouncer TRANSACTION-pooling simulation: a few raw server connections, NO reset between
   transactions (transaction mode runs no server_reset_query), each logical transaction of each
   client handed to whichever server connection is free. This is what a transaction-mode pooler
   does to session state; it is NOT a real pgbouncer (real pooler = B-05, NOT RUN).
   Negative control: the same harness with session-level set_config(..., false) DOES leak.
"""

from __future__ import annotations

import queue
import random
import threading
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

import psycopg
import pytest
from app.platform.db import MAX_OVERFLOW, POOL_SIZE, create_db_engine, session_factory, transaction
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from tests.conftest import DbCluster

from spikes.rls_pooling.conftest import SpikeDb

THREADS = 24
ITERATIONS = 150
SEED = 20261011


@dataclass
class Observations:
    lock: threading.Lock = field(default_factory=threading.Lock)
    errors: list[str] = field(default_factory=list)
    users_per_pid: dict[int, set[uuid.UUID | None]] = field(
        default_factory=lambda: defaultdict(set)
    )
    transactions: int = 0
    pool_timeouts: int = 0  # QueuePool backpressure (not fair/FIFO), retried by the client

    def timeout(self) -> None:
        with self.lock:
            self.pool_timeouts += 1

    def record(self, pid: int, user: uuid.UUID | None) -> None:
        with self.lock:
            self.users_per_pid[pid].add(user)
            self.transactions += 1

    def error(self, message: str) -> None:
        with self.lock:
            self.errors.append(message)


def _run_threads(n: int, target: Callable[[int], None]) -> None:
    threads = [threading.Thread(target=target, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert not any(t.is_alive() for t in threads), "worker thread hung"


def _report(label: str, obs: Observations) -> None:
    shared = sum(1 for users in obs.users_per_pid.values() if len(users) > 1)
    print(  # noqa: T201  (spike evidence, pasted into ADR 0004)
        f"\n[{label}] transactions={obs.transactions} backends={len(obs.users_per_pid)} "
        f"backends_serving_>1_user={shared} pool_timeouts_retried={obs.pool_timeouts} "
        f"errors={len(obs.errors)}"
    )


# --- A. The API pool under concurrency -------------------------------------------------------


@pytest.mark.sec("SEC-TEN-04")
@pytest.mark.parametrize(
    ("role", "pool_size", "max_overflow"),
    [
        ("app_api", POOL_SIZE, MAX_OVERFLOW),  # production sizing (app/platform/db.py)
        ("app_worker", POOL_SIZE, MAX_OVERFLOW),
        ("app_api", 1, 0),  # every transaction on ONE backend, users strictly interleaved
        ("app_api", 2, 0),
    ],
)
def test_no_leak_across_concurrent_users_on_the_api_pool(
    db_cluster: DbCluster, spike_db: SpikeDb, role: str, pool_size: int, max_overflow: int
) -> None:
    engine = create_db_engine(
        db_cluster.url(role, spike_db.name), pool_size=pool_size, max_overflow=max_overflow
    )
    factory = session_factory(engine)
    expected = {u.id: u.n_notes for u in spike_db.users}
    obs = Observations()
    count_sql = text("SELECT user_id, count(*) FROM public.notes GROUP BY user_id")
    ctx_sql = text("SELECT current_setting('app.user_id', true), pg_backend_pid()")

    def worker(i: int) -> None:
        rng = random.Random(SEED + i)
        for _ in range(ITERATIONS):
            user = rng.choice([*spike_db.users, None])  # None = anonymous request
            uid = None if user is None else user.id
            fail = rng.random() < 0.1
            for _attempt in range(20):
                try:
                    with transaction(factory, user_id=uid) as s:
                        ctx, pid = s.execute(ctx_sql).one()
                        rows = {r[0]: r[1] for r in s.execute(count_sql)}
                        if uid is None:
                            if ctx not in (None, "") or rows:
                                obs.error(f"anonymous saw ctx={ctx!r} rows={rows}")
                        elif ctx != str(uid) or rows != {uid: expected[uid]}:
                            obs.error(f"user {uid} saw ctx={ctx!r} rows={rows}")
                        obs.record(pid, uid)
                        if fail:
                            raise _Rollback
                except _Rollback:
                    pass
                except PoolTimeoutError:  # checkout waited > pool_timeout: nothing ran
                    obs.timeout()
                    continue
                except Exception as exc:  # pragma: no cover - surfaced through obs.errors
                    obs.error(f"{type(exc).__name__}: {exc}")
                break
            else:  # pragma: no cover
                obs.error("unit of work never got a connection")

    try:
        _run_threads(THREADS, worker)
    finally:
        engine.dispose()
    _report(f"QueuePool {role} size={pool_size}+{max_overflow}", obs)
    assert obs.errors == []
    assert obs.transactions == THREADS * ITERATIONS
    assert len(obs.users_per_pid) <= pool_size + max_overflow
    # The test is only meaningful if backends really were reused across different users.
    assert all(len(users) > 1 for users in obs.users_per_pid.values())


class _Rollback(Exception):
    pass


# --- B. PgBouncer transaction-mode simulation ------------------------------------------------


def _libpq_url(cluster: DbCluster, role: str, database: str) -> str:
    return (
        make_url(cluster.url(role, database)).set(drivername="postgresql").render_as_string(False)
    )


def _simulate_transaction_pooler(
    cluster: DbCluster, spike: SpikeDb, *, servers: int, clients: int, local: bool
) -> Observations:
    """``clients`` threads, each running transactions that are dispatched per TRANSACTION onto
    ``servers`` shared server connections, with no reset in between (transaction pooling)."""
    url = _libpq_url(cluster, "app_api", spike.name)
    pool: queue.Queue[psycopg.Connection[tuple[object, ...]]] = queue.Queue()
    conns = [psycopg.connect(url, autocommit=False) for _ in range(servers)]
    for conn in conns:
        pool.put(conn)
    expected = {u.id: u.n_notes for u in spike.users}
    obs = Observations()

    def client(i: int) -> None:
        rng = random.Random(SEED * 7 + i)
        for _ in range(ITERATIONS):
            user = rng.choice(spike.users)
            conn = pool.get(timeout=30)  # "server connection" assigned for this transaction
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT current_setting('app.user_id', true), pg_backend_pid()")
                    inherited, pid = cur.fetchone() or (None, 0)
                    if inherited not in (None, ""):
                        obs.error(f"transaction started with inherited app.user_id={inherited}")
                    cur.execute("SELECT set_config('app.user_id', %s, %s)", (str(user.id), local))
                    cur.execute("SELECT user_id, count(*) FROM public.notes GROUP BY user_id")
                    rows = {r[0]: r[1] for r in cur.fetchall()}
                    if rows != {user.id: expected[user.id]}:
                        obs.error(f"user {user.id} saw {rows}")
                    obs.record(int(str(pid)), user.id)
                if rng.random() < 0.5:
                    conn.commit()
                else:
                    conn.rollback()
            except Exception as exc:  # pragma: no cover - surfaced through obs.errors
                obs.error(f"{type(exc).__name__}: {exc}")
                conn.rollback()
            finally:
                pool.put(conn)

    try:
        _run_threads(clients, client)
    finally:
        for conn in conns:
            conn.close()
    return obs


@pytest.mark.sec("SEC-TEN-04")
@pytest.mark.parametrize("servers", [1, 3])
def test_transaction_pooler_simulation_no_leak_with_local_set_config(
    db_cluster: DbCluster, spike_db: SpikeDb, servers: int
) -> None:
    obs = _simulate_transaction_pooler(
        db_cluster, spike_db, servers=servers, clients=12, local=True
    )
    _report(f"pgbouncer-sim set_config(..., true) servers={servers}", obs)
    assert obs.errors == []
    assert obs.transactions == 12 * ITERATIONS
    assert len(obs.users_per_pid) == servers
    assert all(len(users) > 1 for users in obs.users_per_pid.values())


@pytest.mark.sec("SEC-TEN-04")
def test_negative_control_session_level_set_config_leaks_through_the_pooler(
    db_cluster: DbCluster, spike_db: SpikeDb
) -> None:
    """The forbidden form (set_config(..., false)) is caught by the same probes: transactions
    start with the previous client's user. Proves the simulation can detect a leak."""
    obs = _simulate_transaction_pooler(db_cluster, spike_db, servers=2, clients=8, local=False)
    _report("pgbouncer-sim NEGATIVE CONTROL set_config(..., false)", obs)
    inherited = [e for e in obs.errors if "inherited app.user_id" in e]
    assert len(inherited) > 0.5 * obs.transactions
