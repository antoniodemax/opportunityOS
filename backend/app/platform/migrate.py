"""Migration-head lookup and the readiness check (P1-T03; API_SPEC EP-OPS-02).

The expected head comes from the migration scripts shipped in the same image as the code;
the current revision is read from ``alembic_version`` by the runtime role (``app_api`` /
``app_worker`` hold ``SELECT`` on it, granted by revision 0001_baseline).
"""

from __future__ import annotations

import logging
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


def current_revisions(engine: Engine) -> frozenset[str]:
    with engine.connect() as conn, conn.begin():
        rows = conn.execute(text("SELECT version_num FROM public.alembic_version")).scalars()
        return frozenset(str(row) for row in rows)


def database_ready(engine: Engine | None) -> bool:
    """True only if the database is reachable and exactly at the shipped head(s).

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
    if not heads or current != heads:
        log_event(logger, logging.WARNING, "readyz.migrations_not_at_head")
        return False
    return True
