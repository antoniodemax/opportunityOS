"""Capability-separation seed (P1-T07 acceptance 6; ARCHITECTURE import boundaries).

The import-linter contract forbids ``app.worker`` and ``app.queue`` (and from P1-T15 the source
adapters) from importing ``app.approvals``, directly or indirectly. ``app.approvals`` does not
exist yet; the contract is already active so it bites the moment Phase 3 adds the module.
"""

from __future__ import annotations

import configparser
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]
LINT_IMPORTS = shutil.which("lint-imports") or str(Path(sys.executable).parent / "lint-imports")
CONTRACT_ID = "worker-queue-not-approvals"


def _contract() -> dict[str, object]:
    config = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    linter = config["tool"]["importlinter"]
    assert linter["root_package"] == "app"
    (contract,) = [c for c in linter["contracts"] if c.get("id") == CONTRACT_ID]
    return dict(contract)


def test_contract_shape() -> None:
    contract = _contract()
    assert contract["type"] == "forbidden"
    assert set(contract["source_modules"]) >= {"app.worker", "app.queue"}  # type: ignore[arg-type]
    assert contract["forbidden_modules"] == ["app.approvals"]
    assert contract["allow_indirect_imports"] is False


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(cwd)}
    return subprocess.run(  # noqa: S603 - fixed argv, test-controlled
        [LINT_IMPORTS, "--no-cache", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_real_project_keeps_the_contract() -> None:
    result = _run(BACKEND)
    assert result.returncode == 0, result.stdout[-2000:]
    assert "KEPT" in result.stdout
    assert "BROKEN" not in result.stdout


@pytest.mark.parametrize(
    ("source", "importer"),
    [
        ("worker", "import app.approvals\n"),
        ("queue", "from app import approvals  # noqa\n"),
        # indirect: worker -> platform.helper -> approvals (allow_indirect_imports = False)
        ("worker", "import app.platform.helper\n"),
    ],
)
def test_negative_fixture_breaks_the_contract(tmp_path: Path, source: str, importer: str) -> None:
    contract = _contract()
    for package in ("app", "app/worker", "app/queue", "app/platform", "app/approvals"):
        (tmp_path / package).mkdir(parents=True, exist_ok=True)
        (tmp_path / package / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "platform" / "helper.py").write_text(
        "import app.approvals\n", encoding="utf-8"
    )
    (tmp_path / "app" / source / "__init__.py").write_text(importer, encoding="utf-8")
    ini = configparser.ConfigParser()
    ini["importlinter"] = {"root_package": "app"}
    ini[f"importlinter:contract:{CONTRACT_ID}"] = {
        "name": str(contract["name"]),
        "type": "forbidden",
        "source_modules": "\n" + "\n".join(["app.worker", "app.queue"]),
        "forbidden_modules": "\napp.approvals",
        "allow_indirect_imports": "False",
    }
    with (tmp_path / ".importlinter").open("w", encoding="utf-8") as fh:
        ini.write(fh)
    result = _run(tmp_path, "--config", str(tmp_path / ".importlinter"))
    assert result.returncode != 0
    assert "BROKEN" in result.stdout
