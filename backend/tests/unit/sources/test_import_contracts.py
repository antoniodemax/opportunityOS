"""Import-linter contracts for source adapters and matching (review M4; P1-T15 acceptance 2).

The contracts are read from the REAL backend/pyproject.toml and run against a throwaway
package tree named `app` in a temp directory. The clean tree must pass; a jobicy module that
imports `app.platform`, or a matching module that imports `app.sources`, must fail. This
proves the configured contracts bite, not just that today's code happens to comply.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]
CONTRACT_IDS = ("sources-jobicy-allowlist", "matching-no-project-imports")


def _contracts() -> list[dict[str, object]]:
    config = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    contracts: list[dict[str, object]] = config["tool"]["importlinter"]["contracts"]
    return [c for c in contracts if c.get("id") in CONTRACT_IDS]


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _write_tree(root: Path, extra: dict[str, str]) -> Path:
    files = {
        "app/__init__.py": "",
        "app/platform/__init__.py": "",
        "app/platform/db.py": "",
        "app/sources/__init__.py": "",
        "app/sources/adapter.py": "import json\n",
        "app/sources/safe_http.py": "import ipaddress\n",
        "app/sources/sanitize.py": "import re\n",
        "app/sources/jobicy/__init__.py": "from app.sources.jobicy import geo\n",
        "app/sources/jobicy/geo.py": "from app.sources.adapter import json\n",
        "app/sources/jobicy/adapter.py": (
            "import app.sources.adapter\nimport app.sources.safe_http\n"
            "import app.sources.sanitize\n"
        ),
        "app/matching/__init__.py": "from app.matching import taxonomy\n",
        "app/matching/taxonomy.py": "import re\n",
    } | extra
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    lines = ["[tool.importlinter]", 'root_package = "app"', ""]
    for contract in _contracts():
        lines.append("[[tool.importlinter.contracts]]")
        lines.extend(f"{key} = {_toml_value(value)}" for key, value in contract.items())
        lines.append("")
    config = root / "contracts.toml"
    config.write_text("\n".join(lines), encoding="utf-8")
    return config


def _lint(root: Path, config: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"PYTHONPATH": str(root)}
    return subprocess.run(  # noqa: S603 - fixed argv, test-controlled paths
        [
            sys.executable,
            "-c",
            "import sys; from importlinter.cli import lint_imports_command; "
            "sys.exit(lint_imports_command())",
            "--config",
            str(config),
            "--no-cache",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_both_contracts_are_configured() -> None:
    assert sorted(str(c["id"]) for c in _contracts()) == sorted(CONTRACT_IDS)


def test_clean_tree_keeps_both_contracts(tmp_path: Path) -> None:
    result = _lint(tmp_path, _write_tree(tmp_path, {}))
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("extra", "broken"),
    [
        ({"app/sources/jobicy/bad.py": "import app.platform.db\n"}, "sources-jobicy"),
        ({"app/sources/jobicy/bad.py": "from app.matching import taxonomy\n"}, "sources-jobicy"),
        ({"app/matching/bad.py": "import app.sources.adapter\n"}, "matching"),
        ({"app/matching/bad.py": "from app.platform import db\n"}, "matching"),
    ],
)
def test_violation_breaks_the_contract(tmp_path: Path, extra: dict[str, str], broken: str) -> None:
    result = _lint(tmp_path, _write_tree(tmp_path, extra))
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "BROKEN" in output
    assert broken.split("-")[0] in output.lower()
