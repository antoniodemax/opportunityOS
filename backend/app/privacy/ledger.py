"""Deletion ledger kept OUTSIDE the database (P1-T21; DATABASE_SCHEMA 6.3, NFR-PRIV-3).

When ``delete_user`` completes, the worker appends ``{audit_principal_hash, completed_at}`` (no
user id, no email) as one JSON line to an append-only file. The restore runbook replays the
ledger after any restore so deleted users are deleted again (replay through the owner CLI as
``app_migrator``; the drill is Phase 5). Design stub: a local file; production points
``DELETION_LEDGER_PATH`` at storage that is not restored with the database (backup bucket).

The entry is written BEFORE the purge transaction commits: a crash between the two leaves an
entry for a user who asked to be deleted (replay deletes them again, which is the intent),
never a completed purge without an entry.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path


class LedgerError(RuntimeError):
    """The ledger could not be written; the purge must not commit."""


class FileLedger:
    def __init__(self, path: Path) -> None:
        self._path = path

    def append(self, principal_hash: bytes, completed_at: datetime) -> None:
        if len(principal_hash) != 32:
            raise LedgerError("principal hash must be 32 bytes")
        line = json.dumps(
            {
                "audit_principal_hash": principal_hash.hex(),
                "completed_at": completed_at.isoformat(),
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (line + "\n").encode("ascii"))
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            raise LedgerError("deletion ledger unavailable") from None
