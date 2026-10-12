"""Work-arrangement taxonomy (FR-MATCH-4, PRD A-6; TEST_STRATEGY geo_variants cases)."""

from __future__ import annotations

import pytest
from app.matching import WorkArrangement, classify_work_arrangement

W = WorkArrangement


@pytest.mark.parametrize(
    ("raw", "remote", "expected", "countries"),
    [
        ("Anywhere", True, W.WORLDWIDE_REMOTE, ()),
        ("Worldwide", True, W.WORLDWIDE_REMOTE, ()),
        ("Remote - Worldwide", None, W.WORLDWIDE_REMOTE, ()),
        ("Canada, USA", True, W.COUNTRY_REMOTE, ("CA", "US")),
        ("USA", True, W.COUNTRY_REMOTE, ("US",)),
        ("USA / United Kingdom", True, W.COUNTRY_REMOTE, ("US", "GB")),
        ("Remote (Germany)", None, W.COUNTRY_REMOTE, ("DE",)),
        ("", True, W.REMOTE_REGION_UNSTATED, ()),
        (None, True, W.REMOTE_REGION_UNSTATED, ()),
        ("Remote", None, W.REMOTE_REGION_UNSTATED, ()),
        ("Europe", True, W.UNKNOWN, ()),
        ("Mars Colony 7", True, W.UNKNOWN, ()),
        ("USA, Narnia", True, W.UNKNOWN, ()),
        ("", None, W.UNKNOWN, ()),
        (None, None, W.UNKNOWN, ()),
        ("Hybrid - Berlin, Germany", None, W.HYBRID, ()),
        ("On-site, Nairobi", None, W.ONSITE, ()),
        ("Germany", False, W.ONSITE, ()),
        ("Germany", None, W.UNKNOWN, ()),
    ],
)
def test_geo_variants(
    raw: str | None, remote: bool | None, expected: WorkArrangement, countries: tuple[str, ...]
) -> None:
    result = classify_work_arrangement(raw, remote=remote)
    assert result.arrangement == expected
    assert result.country_restrictions == countries
    assert (
        result.arrangement != W.WORLDWIDE_REMOTE
        or "remote" in (raw or "").lower()
        or (raw in {"Anywhere", "Worldwide"})
    )


@pytest.mark.parametrize(
    ("raw", "remote"),
    [
        ("Anywhere", True),
        ("Canada, USA", True),
        ("Hybrid - Berlin", None),
        ("", True),
        ("Remote", None),
    ],
)
def test_classification_cites_a_span_that_exists(raw: str, remote: bool | None) -> None:
    result = classify_work_arrangement(raw, remote=remote, field="location")
    ev = result.evidence
    assert ev is not None
    if ev.span is not None:
        assert ev.source == "location"
        assert raw[ev.span[0] : ev.span[1]] == ev.quote
    else:
        assert ev.source == "remote_flag"


def test_unparseable_is_never_worldwide() -> None:
    for raw in ("???", "TBD", "Remote-ish", "EMEA", "LATAM", "Global-ish team in USA"):
        assert classify_work_arrangement(raw, remote=True).arrangement != W.WORLDWIDE_REMOTE
