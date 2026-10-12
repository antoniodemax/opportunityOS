"""Privacy units (T21 review L-3, L-4)."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.platform.registry import USER_OWNED
from app.privacy import ledger as ledger_mod
from app.privacy.ledger import FileLedger
from app.privacy.service import EXPORT_COVERAGE


def test_every_user_owned_table_has_an_export_decision() -> None:
    """L-4: a new U/C table fails here until it gets an export hook or a recorded exclusion."""
    assert set(EXPORT_COVERAGE) == set(USER_OWNED)
    for table, decision in EXPORT_COVERAGE.items():
        assert decision.startswith(("export:", "excluded:")), table


def test_ledger_fsyncs_the_file_and_the_new_parent_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[str] = []
    real_fsync = os.fsync

    def spy(fd: int) -> None:
        synced.append(os.readlink(f"/proc/self/fd/{fd}"))
        real_fsync(fd)

    monkeypatch.setattr(ledger_mod.os, "fsync", spy)
    path = tmp_path / "new-dir" / "ledger.jsonl"
    at = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)
    FileLedger(path).append(b"\x01" * 32, at)
    assert str(path) in synced
    assert str(path.parent) in synced
    entry = json.loads(path.read_text())
    assert entry == {"audit_principal_hash": "01" * 32, "completed_at": at.isoformat()}
