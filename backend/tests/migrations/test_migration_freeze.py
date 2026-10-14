"""Migration freeze: an applied revision is never edited in place (review L7, PROGRESS T21 notes).

0002 and 0003 were amended in place before any release. On 2026-10-13 the shared development
database (built before those edits) and a fresh database upgraded from these files gave
byte-identical ``pg_dump --schema-only`` output, so no database diverged. From here on a
schema change is a NEW revision: this test fails when a frozen file's bytes change. To freeze a
new revision once it is committed, add its SHA-256 here; never update an existing hash.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from app.platform.migrate import BACKEND_DIR

VERSIONS = BACKEND_DIR / "migrations" / "versions"

FROZEN: dict[str, str] = {
    "0001_baseline.py": "9b116a42097a0ff1bb96ede7943be3708c1846d73c5d8d6b68a947eeadc7cf58",
    "0002_audit_queue.py": "941027452411f2a3567b040d36d4e9fb14d707264ffbcaabfc382523baab8351",
    "0003_identity.py": "a9b95b8d16927f760caecd441cdfa3ab01ea64975d1075f01405cfddb4c4cfb6",
    "0004_profile.py": "1a336fdabf9536e9732138c4b7f9ff3498c64c95a91ddf54ac3ec5e588c1b53c",
    "0005_sources_jobs.py": "e2b2d6d87c32c7899bf89d2b5f74f3a33f8b21e6f238e087872e3a3004a3169e",
    "0006_jobs_hardening.py": "245e1bef5ff7f4682d5061c987e88089c0495208b6d96699800b8b7087679843",
    "0007_privacy.py": "edc85a99066e7600215620c163c586621f4ae63ada6b0db0a8e09ca7586d2f01",
    "0008_admin_ops.py": "e65384dc80124c968fb80413c8120bc5525be56e97e02180080098b1cd140d64",
}


def frozen_violations(directory: Path, frozen: dict[str, str]) -> list[str]:
    problems: list[str] = []
    for name, expected in sorted(frozen.items()):
        path = directory / name
        if not path.is_file():
            problems.append(f"{name}: frozen revision is missing (never delete or rename one)")
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            problems.append(f"{name}: edited in place; add a new revision instead")
    newest_frozen = max(frozen)
    for path in sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.py")):
        if path.name not in frozen and path.name < newest_frozen:
            problems.append(f"{path.name}: unfrozen revision older than {newest_frozen}")
    return problems


def test_frozen_revisions_are_unchanged() -> None:
    assert frozen_violations(VERSIONS, FROZEN) == []


def test_check_detects_an_in_place_edit(tmp_path: Path) -> None:
    copy = tmp_path / "versions"
    shutil.copytree(VERSIONS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    target = copy / "0003_identity.py"
    target.write_bytes(target.read_bytes() + b"\n# edited\n")
    assert frozen_violations(copy, FROZEN) == [
        "0003_identity.py: edited in place; add a new revision instead"
    ]


def test_check_detects_a_deleted_or_inserted_revision(tmp_path: Path) -> None:
    copy = tmp_path / "versions"
    shutil.copytree(VERSIONS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "0004_profile.py").unlink()
    (copy / "0004_sneaky.py").write_text("# inserted between frozen revisions\n")
    assert frozen_violations(copy, FROZEN) == [
        "0004_profile.py: frozen revision is missing (never delete or rename one)",
        "0004_sneaky.py: unfrozen revision older than 0008_admin_ops.py",
    ]
