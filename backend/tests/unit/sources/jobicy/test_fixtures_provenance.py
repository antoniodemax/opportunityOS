"""Every Jobicy fixture is labelled synthetic (no live recording authorized: D-001, B-03)."""

from __future__ import annotations

import json

from tests.unit.sources.jobicy.helpers import FIXTURES


def test_all_fixtures_are_labelled_synthetic() -> None:
    files = sorted(FIXTURES.glob("*.json"))
    assert files, "no fixtures found"
    for path in files:
        assert path.name.startswith("synthetic_"), path.name
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["provenance"].startswith("SYNTHETIC"), path.name
        assert data["request"]["method"] == "GET"


def test_retry_after_fixtures_say_the_header_format_was_not_observed() -> None:
    for path in FIXTURES.glob("synthetic_429_retry_after_*.json"):
        assert "NOT observed" in json.loads(path.read_text(encoding="utf-8"))["provenance"]
