"""Profile validation and completeness rules without a database (P1-T12; FR-PROF-1..4).

API_SPEC 1.4 / 5 (EP-PROF-02, EP-PROF-04): ``extra="forbid"``, URL fields http/https only,
max lengths, salary needs currency and period together (no conversion), null clears a field.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from app.platform.errors import ValidationFailed
from app.profile import schemas
from app.profile.service import completeness, merge_preferences
from pydantic import ValidationError

EMPTY = schemas.PreferencesOut()


# --- Fact bodies (EP-PROF-04/05) -----------------------------------------------------------------


def test_client_cannot_send_source_or_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["skills"].model_validate({"name": "Go", "source": "user_entered"})
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["skills"].model_validate(
            {"name": "Go", "source": "confirmed_from_extraction"}
        )
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["links"].model_validate(
            {"label": "x", "url": "https://a.example", "user_id": "x"}
        )


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,hi",
        "ftp://files.example",
        "//no-scheme.example",
        "https://",
        "https:// space.example",
        "HTTPS://upper.example",
        "file:///etc/passwd",
    ],
)
@pytest.mark.parametrize("collection", ["projects", "credentials", "links"])
def test_url_fields_accept_http_and_https_only(collection: str, url: str) -> None:
    base = {"projects": {"name": "p"}, "credentials": {"name": "c"}, "links": {"label": "l"}}
    with pytest.raises(ValidationError):
        schemas.IN_MODELS[collection].model_validate({**base[collection], "url": url})


@pytest.mark.parametrize("url", ["https://example.com/a?b=1", "http://example.com"])
def test_valid_urls_pass(url: str) -> None:
    assert schemas.IN_MODELS["links"].model_validate({"label": "l", "url": url}).url == url


def test_required_fields_and_lengths() -> None:
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["skills"].model_validate({})
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["skills"].model_validate({"name": "x" * 101})
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["skills"].model_validate({"name": "   "})
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["experiences"].model_validate(
            {"title": "t", "company": "c", "start_date": "2020-01-01", "description": "d" * 4001}
        )
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["links"].model_validate({"label": "l"})  # url required


def test_end_date_before_start_date_is_rejected() -> None:
    with pytest.raises(ValidationError):
        schemas.IN_MODELS["experiences"].model_validate(
            {"title": "t", "company": "c", "start_date": "2021-01-01", "end_date": "2020-01-01"}
        )
    ok = schemas.IN_MODELS["experiences"].model_validate(
        {"title": "t", "company": "c", "start_date": "2020-01-01", "end_date": None}
    )
    assert ok.model_dump()["start_date"] == date(2020, 1, 1)


def test_optional_blank_strings_become_null() -> None:
    fact = schemas.IN_MODELS["skills"].model_validate({"name": " Go ", "level": "  "})
    assert fact.model_dump() == {"name": "Go", "level": None, "years": None}


def test_patch_models_are_partial_but_still_strict() -> None:
    patch = schemas.PATCH_MODELS["skills"].model_validate({"level": "expert"})
    assert patch.model_dump(exclude_unset=True) == {"level": "expert"}
    with pytest.raises(ValidationError):
        schemas.PATCH_MODELS["skills"].model_validate({"source": "user_entered"})
    with pytest.raises(ValidationError):
        schemas.PATCH_MODELS["links"].model_validate({"url": "javascript:x"})


# --- Preferences (EP-PROF-02) ------------------------------------------------------------------


def _patch(**values: object) -> schemas.PreferencesPatch:
    return schemas.PreferencesPatch.model_validate(values)


def test_preferences_reject_unknown_fields_and_bad_enums() -> None:
    with pytest.raises(ValidationError):
        _patch(nickname="x")
    with pytest.raises(ValidationError):
        _patch(seniority="wizard")
    with pytest.raises(ValidationError):
        _patch(work_arrangements=["remote_region_unstated"])
    with pytest.raises(ValidationError):
        _patch(target_countries=["usa"])
    with pytest.raises(ValidationError):
        _patch(salary_currency="usd")


def test_salary_requires_currency_and_period_together() -> None:
    with pytest.raises(ValidationFailed):
        merge_preferences(EMPTY, _patch(salary_min=1000))
    with pytest.raises(ValidationFailed):
        merge_preferences(EMPTY, _patch(salary_min=1000, salary_currency="EUR"))
    with pytest.raises(ValidationFailed):
        merge_preferences(EMPTY, _patch(salary_currency="EUR"))
    with pytest.raises(ValidationFailed):
        merge_preferences(
            EMPTY,
            _patch(salary_min=2, salary_max=1, salary_currency="EUR", salary_period="year"),
        )
    ok = merge_preferences(
        EMPTY, _patch(salary_min=1000, salary_currency="EUR", salary_period="month")
    )
    assert (ok.salary_min, ok.salary_currency, ok.salary_period) == (
        Decimal(1000),
        "EUR",
        "month",
    )


def test_null_clears_and_absent_keeps() -> None:
    start = merge_preferences(
        EMPTY,
        _patch(
            headline="Engineer",
            languages=["English", "Swahili", "English"],
            salary_min=1,
            salary_currency="KES",
            salary_period="month",
        ),
    )
    assert start.languages == ["English", "Swahili"]  # de-duplicated, order kept
    after = merge_preferences(start, _patch(headline=None, languages=None))
    assert after.headline is None
    assert after.languages == []
    assert after.salary_currency == "KES"  # absent keys are untouched
    cleared = merge_preferences(
        after,
        _patch(salary_min=None, salary_currency=None, salary_period=None),
    )
    assert (cleared.salary_min, cleared.salary_currency, cleared.salary_period) == (
        None,
        None,
        None,
    )


# --- Completeness (FR-PROF-4) ------------------------------------------------------------------


def test_completeness_lists_missing_match_inputs_with_impact() -> None:
    missing = completeness(EMPTY, dict.fromkeys(schemas.COLLECTIONS, 0))
    fields = [m.field for m in missing]
    assert fields == [
        "skills",
        "seniority",
        "role_preferences",
        "work_arrangements",
        "salary",
        "current_country",
        "target_countries",
        "relocation",
        "sponsorship_needed",
        "languages",
    ]
    assert all(m.impact for m in missing)


def test_complete_profile_has_nothing_missing() -> None:
    full = merge_preferences(
        EMPTY,
        _patch(
            seniority="senior",
            role_preferences=["Backend engineer"],
            work_arrangements=["worldwide_remote"],
            salary_min=1,
            salary_currency="USD",
            salary_period="year",
            current_country="KE",
            target_countries=["DE"],
            relocation="yes",
            sponsorship_needed="no",
            languages=["English"],
        ),
    )
    assert completeness(full, {**dict.fromkeys(schemas.COLLECTIONS, 0), "skills": 3}) == []
