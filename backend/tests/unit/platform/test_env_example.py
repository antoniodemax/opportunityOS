"""NFR-SEC-7.2: ``.env.example`` documents every setting the API and the worker read.

Both files are read at test time: the setting names come from the ``Settings`` model in
``app/platform/settings.py`` (one model serves both roles; ``load_settings("api")`` and
``load_settings("worker")`` differ only in which names they require or refuse), and the
documented names come from the repository-root ``.env.example``. A name counts as documented
when the template assigns it, active (``NAME=``) or commented out (``# NAME=...``, used for
values that must not be set in the shared file).

``EXCLUDED`` lists setting names that are deliberately absent, each with its reason; an
exclusion that is no longer a setting (stale) fails too. The negative control runs the same
checker on a template missing a name.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
ENV_EXAMPLE = REPO_ROOT / ".env.example"

# Setting names intentionally not in .env.example, with the reason. Keep empty unless a
# setting must not appear even commented out.
EXCLUDED: dict[str, str] = {}

_ASSIGN = re.compile(r"^\s*(?:#\s*)?([A-Z][A-Z0-9_]*)=", re.MULTILINE)


def setting_names() -> set[str]:
    """Environment names the Settings model reads (field names, or their aliases)."""
    from app.platform.settings import Settings

    names: set[str] = set()
    for field_name, info in Settings.model_fields.items():
        alias = info.validation_alias or info.alias
        names.add((alias if isinstance(alias, str) else field_name).upper())
    return names


def documented_names(template: str) -> set[str]:
    return set(_ASSIGN.findall(template))


def missing_names(settings: set[str], template: str) -> list[str]:
    return sorted(settings - documented_names(template) - set(EXCLUDED))


@pytest.mark.req("NFR-SEC-7.2")
def test_nfr_sec_7_2__every_setting_is_in_env_example() -> None:
    names = setting_names()
    assert {"APP_ENV", "DATABASE_URL", "EMAIL_SEAL_PRIVATE_KEY", "K_GATE_CURRENT"} <= names
    template = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert missing_names(names, template) == [], (
        "settings read by app/platform/settings.py but not documented in .env.example"
    )


@pytest.mark.req("NFR-SEC-7.2")
def test_nfr_sec_7_2__exclusions_are_current_and_justified() -> None:
    names = setting_names()
    for name, reason in EXCLUDED.items():
        assert name in names, f"stale exclusion {name}: not a setting any more"
        assert len(reason.strip()) >= 10, f"exclusion {name} needs a reason"


def test_negative_control_a_missing_name_is_reported() -> None:
    template = "APP_ENV=development\n# DATABASE_URL=postgresql://...\nDEBUG=false\n"
    assert documented_names(template) == {"APP_ENV", "DATABASE_URL", "DEBUG"}
    missing = missing_names({"APP_ENV", "DATABASE_URL", "DEBUG", "LOG_LEVEL"}, template)
    assert missing == ["LOG_LEVEL"]
    # A name only mentioned in prose is not documented as a variable.
    assert missing_names({"LOG_LEVEL"}, "# set LOG_LEVEL to INFO\n") == ["LOG_LEVEL"]
