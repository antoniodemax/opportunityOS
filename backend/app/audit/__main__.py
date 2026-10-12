"""``python -m app.audit verify [--scope S]`` (DATABASE_SCHEMA 6.2 Verification).

Connects with the runtime ``DATABASE_URL`` (app roles hold SELECT on the audit tables), walks
each chain and recomputes every hash. Exit 0 when every chain verifies, 1 when one does not,
2 on configuration errors. Output is structured, allow-listed log events only (no row
content, no URL).
"""

from __future__ import annotations

import argparse
import logging
import sys

from app.audit.chain import list_scopes, verify_chain
from app.platform.db import create_db_engine
from app.platform.logging import configure_logging, log_event
from app.platform.settings import SettingsError, load_settings

logger = logging.getLogger("app.audit")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.audit")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="recompute the hash chain(s)")
    verify.add_argument("--scope", help="one chain ('system' or 'u:<principal>'); default all")
    args = parser.parse_args(argv)

    configure_logging("INFO")
    try:
        settings = load_settings()
    except SettingsError:
        log_event(logger, logging.ERROR, "audit.settings_refused")
        return 2
    if settings.database_url is None:
        log_event(logger, logging.ERROR, "audit.no_database_url")
        return 2
    engine = create_db_engine(settings.database_url.get_secret_value(), pool_size=1)
    failed = 0
    try:
        with engine.connect() as conn, conn.begin():
            scopes = [args.scope] if args.scope else list_scopes(conn)
            for scope in scopes:
                result = verify_chain(conn, scope)
                if not result.ok:
                    failed += 1
                    log_event(
                        logger,
                        logging.ERROR,
                        "audit.verify_failed",
                        error_code=result.reason,
                        count=result.first_bad_seq,
                    )
            log_event(
                logger,
                logging.INFO,
                "audit.verify_ok" if failed == 0 else "audit.verify_done",
                count=len(scopes),
            )
    finally:
        engine.dispose()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
