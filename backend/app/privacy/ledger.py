"""Deletion ledger kept OUTSIDE the database (P1-T21; DATABASE_SCHEMA 6.3, NFR-PRIV-3).

When ``delete_user`` completes, the worker appends
``{audit_principal_hash, completed_at, deletion_request_id}`` (no user id, no email; the
request id is random and recorded since T22A so replay can skip a request that is
``cancelled`` in a restored database; older lines without it are still replayed) as one JSON
line to an append-only file. The restore runbook replays the
ledger after any restore so deleted users are deleted again (replay through the owner CLI as
``app_migrator``; the drill is Phase 5). Design stub: a local file; production points
``DELETION_LEDGER_PATH`` at storage that is not restored with the database (backup bucket).

The entry is written BEFORE the purge transaction commits: a crash between the two leaves an
entry for a user who asked to be deleted (replay deletes them again, which is the intent),
never a completed purge without an entry.

Replay rule (owner CLI, T22A): replay only entries whose request is ``completed``; a request the
owner CANCELLED (CLI) never produced an entry, and replay must skip any request id that is
``cancelled`` in the restored database. The file and, when it is created, its directory entry
are fsynced so an acknowledged append survives a crash (review L-3).
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path


class LedgerError(RuntimeError):
    """The ledger could not be written; the purge must not commit."""


class FileLedger:
    def __init__(self, path: Path) -> None:
        self._path = path

    def append(
        self,
        principal_hash: bytes,
        completed_at: datetime,
        request_id: uuid.UUID | None = None,
    ) -> None:
        if len(principal_hash) != 32:
            raise LedgerError("principal hash must be 32 bytes")
        entry = {
            "audit_principal_hash": principal_hash.hex(),
            "completed_at": completed_at.isoformat(),
        }
        if request_id is not None:
            entry["deletion_request_id"] = str(request_id)
        line = json.dumps(
            entry,
            separators=(",", ":"),
            sort_keys=True,
        )
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            created = not self._path.exists()
            fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (line + "\n").encode("ascii"))
                os.fsync(fd)
            finally:
                os.close(fd)
            if created:  # make the new directory entry durable too
                dir_fd = os.open(self._path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except OSError:
            raise LedgerError("deletion ledger unavailable") from None
