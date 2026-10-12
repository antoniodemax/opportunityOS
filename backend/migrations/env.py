"""Alembic environment (P1-T03; DATABASE_SCHEMA 11 rule 2).

- The URL comes ONLY from ``MIGRATOR_DATABASE_URL`` (role ``app_migrator``), never from
  alembic.ini and never from the runtime ``DATABASE_URL``. Tests may pass a URL or an open
  connection through ``config.attributes`` instead.
- ``compare_type=True`` and the shared naming convention (``app.platform.db.metadata``).
- Error messages name the variable only, never the URL.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

import app.audit.models
import app.identity.models
import app.jobs.models
import app.privacy.models
import app.profile.models
import app.queue.models  # noqa: F401  (register every model on Base.metadata for M-drift)
from alembic import context
from app.platform.db import Base
from sqlalchemy import Connection, create_engine, pool

config = context.config
if config.config_file_name is not None and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

MIGRATOR_ENV = "MIGRATOR_DATABASE_URL"


class MigratorUrlMissing(RuntimeError):
    """MIGRATOR_DATABASE_URL is not set (the message never contains a URL)."""


def _migrator_url() -> str:
    url = config.attributes.get("migrator_url") or os.environ.get(MIGRATOR_ENV, "")
    if not url:
        raise MigratorUrlMissing(f"{MIGRATOR_ENV} is not set; migrations run as app_migrator")
    return str(url)


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        transaction_per_migration=True,
    )


def run_migrations_offline() -> None:
    context.configure(
        url=_migrator_url(),
        target_metadata=target_metadata,
        compare_type=True,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(_migrator_url(), poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as conn:
            _configure(conn)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
