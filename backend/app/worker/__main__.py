"""``python -m app.worker`` (P1-T07 acceptance 5).

- default: polling loop; SIGTERM/SIGINT finish the current job, then exit 0;
- ``--once``: drain due jobs, run retention once, exit 0 (for hosts that only offer scheduled
  one-shot runs, ADR 0005);
- exit 2 on unsafe configuration (no ``DATABASE_URL``, refused settings, or a role other than
  ``app_worker``). Output: allow-listed JSON log events only (no URL, no message text).
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from types import FrameType

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.email.disabled import DisabledSender
from app.email.outbox import OutboxSender
from app.email.port import EmailSender
from app.email.smtp import SmtpSender
from app.platform.db import create_db_engine, session_factory
from app.platform.logging import configure_logging, log_event
from app.platform.settings import Settings, SettingsError, load_settings
from app.worker.handlers import build_handlers
from app.worker.loop import ScheduledTask, Worker

logger = logging.getLogger("app.worker")


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    parser.add_argument("--once", action="store_true", help="drain due jobs, then exit 0")
    parser.add_argument("--poll-interval", type=float, default=1.0, help="seconds when idle")
    parser.add_argument("--batch", type=int, default=5, help="jobs claimed per round")
    parser.add_argument("--heartbeat-file", type=Path, default=None, help="touched every round")
    return parser.parse_args(argv)


def email_sender(settings: Settings) -> EmailSender:
    if settings.email_adapter == "disabled":
        return DisabledSender()  # never sends; send_email jobs go dead (EMAIL_DISABLED)
    if settings.email_configured and settings.smtp_host and settings.smtp_from:
        return SmtpSender(
            settings.smtp_host,
            settings.smtp_port,
            settings.smtp_from,
            tls=settings.smtp_tls,
            username=settings.smtp_username,
            password=settings.smtp_password.get_secret_value() or None,
        )
    return OutboxSender(settings.app_env)  # refuses outside development/test


def deletion_ledger_path(settings: Settings) -> Path | None:
    """P1-T21: the ledger lives outside the database. Local runs default to a file under the
    system temp directory; staging/production refuse to start without DELETION_LEDGER_PATH
    (``load_settings("worker")``, review L-3)."""
    if settings.deletion_ledger_path:
        return Path(settings.deletion_ledger_path)
    if settings.is_local:
        import tempfile

        return Path(tempfile.gettempdir()) / "opportunity-os" / "deletion-ledger.jsonl"
    return None  # unreachable outside local envs: settings refused already


def ingestion_task(
    factory: sessionmaker[Session], heartbeat: Callable[[], None] | None = None
) -> ScheduledTask:
    """P1-T17: ingestion on the inline schedule. Only sources the register has ENABLED are
    fetched (DB CHECK: complete entry + owner approval); Jobicy is seeded disabled (D-001)."""
    from app.sources.ingest import INGEST_CHECK_INTERVAL_S, Ingestor
    from app.sources.safe_http import SafeHttpClient

    def http_factory(adapter_key: str, allowed_hosts: frozenset[str]) -> SafeHttpClient:
        return SafeHttpClient(allowed_hosts)

    ingestor = Ingestor(factory, http_factory, heartbeat=heartbeat)
    return ScheduledTask("ingest_sources", INGEST_CHECK_INTERVAL_S, ingestor.run_due)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    configure_logging("INFO")  # before settings, so their warnings are JSON events too
    try:
        settings = load_settings("worker")
    except SettingsError:
        log_event(logger, logging.ERROR, "worker.settings_refused")
        return 2
    configure_logging(settings.log_level)
    if settings.database_url is None:
        log_event(logger, logging.ERROR, "worker.no_database_url")
        return 2

    engine = create_db_engine(settings.database_url.get_secret_value(), pool_size=2, max_overflow=0)
    worker = Worker(
        session_factory(engine),
        build_handlers(
            private_key=settings.email_seal_private_key.get_secret_value(),
            sender=email_sender(settings),
            base_url=settings.public_app_url,
            ledger_path=deletion_ledger_path(settings),
        ),
        batch_size=args.batch,
        poll_interval=args.poll_interval,
        heartbeat=args.heartbeat_file,
    )
    # Review M4: ingestion beats the worker heartbeat between pages and every 100 items.
    worker.scheduled = (ingestion_task(session_factory(engine), worker.beat),)

    def _stop(signum: int, _frame: FrameType | None) -> None:
        log_event(logger, logging.INFO, "worker.stop_requested")
        worker.stop()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        try:
            worker.check_role()
        except RuntimeError:
            log_event(logger, logging.ERROR, "worker.wrong_role")
            return 2
        except SQLAlchemyError as exc:
            log_event(logger, logging.ERROR, "worker.database_unavailable", exc=exc)
            return 2
        if args.once:
            worker.run_once()
        else:
            worker.run_forever()
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
