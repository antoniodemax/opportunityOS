"""Migration-head lookup and the readiness check (P1-T03; API_SPEC EP-OPS-02).

The expected head comes from the migration scripts shipped in the same image as the code;
the current revision is read from ``alembic_version`` by the runtime role (``app_api`` /
``app_worker`` hold ``SELECT`` on it, granted by revision 0001_baseline).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.platform.logging import log_event

logger = logging.getLogger("app.platform.migrate")

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def alembic_config(ini_path: Path = ALEMBIC_INI) -> Config:
    return Config(str(ini_path))


@lru_cache(maxsize=1)
def expected_heads() -> frozenset[str]:
    """Head revision ids of the shipped migration scripts (normally exactly one)."""
    return frozenset(ScriptDirectory.from_config(alembic_config()).get_heads())


@lru_cache(maxsize=1)
def known_revisions() -> frozenset[str]:
    """Every revision id shipped in this image (heads and their ancestors)."""
    script = ScriptDirectory.from_config(alembic_config())
    return frozenset(rev.revision for rev in script.walk_revisions())


def current_revisions(engine: Engine) -> frozenset[str]:
    with engine.connect() as conn, conn.begin():
        rows = conn.execute(text("SELECT version_num FROM public.alembic_version")).scalars()
        return frozenset(str(row) for row in rows)


def database_ready(engine: Engine | None, *, allow_db_ahead: bool = False) -> bool:
    """True only if the database is reachable and exactly at the shipped head(s).

    ``allow_db_ahead`` (``READYZ_ALLOW_DB_AHEAD``, opt-in, default off): after an image
    rollback across a migration the database carries a revision this image does not know;
    that case is then reported ready with a WARNING event ``readyz.db_ahead`` (the revision id
    is not logged). An empty database or a KNOWN older revision is never ready.

    Never raises; failures are logged as an event plus exception class (no message text,
    no URL, no parameters).
    """
    if engine is None:
        log_event(logger, logging.WARNING, "readyz.no_database_url")
        return False
    try:
        current = current_revisions(engine)
    except SQLAlchemyError as exc:
        log_event(logger, logging.WARNING, "readyz.database_unavailable", exc=exc)
        return False
    heads = expected_heads()
    if allow_db_ahead and heads and current and not (current & known_revisions()):
        log_event(logger, logging.WARNING, "readyz.db_ahead")
        return True
    if not heads or current != heads:
        log_event(logger, logging.WARNING, "readyz.migrations_not_at_head")
        return False
    return True


# /readyz is public (EP-OPS-02): cache the result so a flood of probes costs at most one
# database round trip per window (RG1 review L4). The edge should still restrict /readyz
# (IMPLEMENTATION_PLAN P1-T29).
READINESS_TTL_S = 1.5


class ReadinessProbe:
    """``database_ready`` with a short result cache (both ok and not_ready are cached)."""

    def __init__(
        self,
        engine: Engine | None,
        *,
        ttl_s: float = READINESS_TTL_S,
        check: Callable[[Engine | None], bool] = database_ready,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 0 < ttl_s <= 2.0:
            raise ValueError("readiness ttl must be in (0, 2] seconds")
        self._engine = engine
        self._ttl = ttl_s
        self._check = check
        self._clock = clock
        self._lock = threading.Lock()
        self._expires = float("-inf")
        self._value = False

    def ready(self) -> bool:
        with self._lock:
            now = self._clock()
            if now >= self._expires:
                self._value = self._check(self._engine)
                self._expires = now + self._ttl
            return self._value
