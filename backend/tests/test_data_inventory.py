"""Data inventory coverage (P1-T21; DATABASE_SCHEMA 11.8, NFR-PRIV-1).

Every table a model declares must have a row in ``docs/DATA_INVENTORY.md`` (Phase 1 tables).
Table-level only: column groups in the inventory are prose ("timestamps", "salary fields"), so
a per-column check is not yet mechanical (recorded as a T21 remaining item).
"""

from __future__ import annotations

from pathlib import Path

import app.audit.models
import app.identity.models
import app.jobs.models
import app.privacy.models
import app.profile.models
import app.queue.models  # noqa: F401  (register every model on Base.metadata)
from app.platform.db import Base

INVENTORY = Path(__file__).resolve().parents[2] / "docs" / "DATA_INVENTORY.md"


def _first_cells() -> list[str]:
    cells = []
    for line in INVENTORY.read_text(encoding="utf-8").splitlines():
        if line.startswith("| `"):
            cells.append(line.split("|")[1])
    return cells


def _covered(table: str, cells: list[str]) -> bool:
    for cell in cells:
        if f"`{table}`" in cell or f"`{table}." in cell:
            return True
        # "`profiles` + `profile_skills/experiences/...`" groups the profile child tables
        if (
            table.startswith("profile_")
            and "profile_" in cell
            and table.removeprefix("profile_") in cell
        ):
            return True
    return False


def test_every_model_table_has_an_inventory_row() -> None:
    cells = _first_cells()
    assert cells, "inventory table not found"
    missing = sorted(t for t in Base.metadata.tables if not _covered(t, cells))
    assert missing == []


def test_the_check_fails_for_an_unlisted_table() -> None:
    assert not _covered("brand_new_table", _first_cells())
