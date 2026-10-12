"""Jobicy normalize(): field mapping, trusted-input rules, geo, quarantine, XSS/PII, dedup."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from app.sources.adapter import NormalizedJob, QuarantineError
from app.sources.jobicy import ATTRIBUTION_TEXT, JobicyAdapter, classify_geo
from pydantic import ValidationError

from tests.unit.sources.jobicy.helpers import items

FETCHED = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)
ADAPTER = JobicyAdapter()


def norm(item: Any) -> NormalizedJob:
    return ADAPTER.normalize(item, fetched_at=FETCHED)


def by_id(name: str) -> dict[int | str, dict[str, Any]]:
    return {i["id"]: i for i in items(name) if isinstance(i, dict) and "id" in i}


PAGE1 = by_id("synthetic_page1_normal.json")
PAGE2 = by_id("synthetic_page2_continuation.json")


def test_full_field_mapping() -> None:
    raw = PAGE1[110001]
    job = norm(raw)
    assert job.source == "jobicy"
    assert job.source_job_id == "110001"
    assert job.canonical_url == raw["url"]
    assert job.apply_url is None  # D2
    assert job.title == "Senior Backend Engineer"
    assert job.company == "Acme Remote Ltd"
    assert job.work_arrangement == "worldwide_remote"
    assert job.categories == ["Software Engineering"]
    assert job.employment_type == "full-time"
    assert job.seniority == "Senior"
    assert job.excerpt == "Acme Remote Ltd is hiring a Senior Backend Engineer."
    assert job.salary_min == Decimal("90000")
    assert job.salary_max == Decimal("120000")
    assert job.salary_currency == "USD"
    assert job.salary_period == "year"
    assert job.posted_at == datetime(2026, 10, 10, 9, 30, tzinfo=UTC)
    assert job.fetched_at == FETCHED
    assert job.status == "active"
    assert job.attribution_text == ATTRIBUTION_TEXT == "Jobs provided by Jobicy"
    assert job.license_note
    assert job.adapter_version == ADAPTER.adapter_version
    assert job.description_sanitized[0]["type"] == "paragraph"
    assert "<" not in job.description_text
    assert job.raw_description_sha256 == hashlib.sha256(raw["jobDescription"].encode()).digest()
    assert len(job.raw_payload_hash) == 32
    assert len(job.raw_hash) == 32


def test_sponsorship_is_always_unstated_without_evidence() -> None:
    for raw in [*PAGE1.values(), *PAGE2.values()]:
        job = norm(raw)
        assert job.sponsorship_status == "unstated"
        assert job.sponsorship_evidence_quote is None
        assert job.sponsorship_evidence_url is None


def test_no_logo_and_no_raw_html_anywhere_on_the_job() -> None:
    names = {f.name for f in dataclasses.fields(NormalizedJob)}
    assert not any("logo" in n for n in names)
    assert "raw_description" not in names
    assert "description_html" not in names
    job = norm(PAGE1[110001])
    dumped = json.dumps(dataclasses.asdict(job), default=str)
    assert PAGE1[110001]["companyLogo"] not in dumped
    assert "logo-110001" not in dumped
    assert "<p>" not in dumped


def test_model_refuses_a_logo_field() -> None:
    job = norm(PAGE1[110001])
    data = dataclasses.asdict(job) | {"company_logo_url": "https://jobicy.com/logo.png"}
    with pytest.raises(ValidationError):
        NormalizedJob(**data)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"sponsorship_evidence_quote": "We sponsor visas"}, "must not carry evidence"),
        ({"sponsorship_status": "available"}, "requires evidence"),
        ({"canonical_url": "http://jobicy.com/jobs/1"}, "url_not_https"),
        ({"apply_url": "https://10.0.0.1/apply"}, "url_ip_literal"),
        ({"fetched_at": datetime(2026, 10, 12)}, "timezone-aware"),
        ({"salary_currency": "usd"}, "ISO 4217"),
        ({"work_arrangement": "country_remote"}, "country_restrictions"),
    ],
)
def test_model_invariants(changes: dict[str, Any], message: str) -> None:
    data = dataclasses.asdict(norm(PAGE1[110001])) | changes
    with pytest.raises(ValidationError, match=message):
        NormalizedJob(**data)


def test_salary_strings_lower_case_currency_and_monthly_period() -> None:
    job = norm(PAGE1[110006])
    assert job.salary_min == Decimal("4000")
    assert job.salary_max == Decimal("5500")
    assert job.salary_currency == "GBP"
    assert job.salary_period == "month"


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        ({"salaryMin": -1, "salaryMax": 5, "salaryCurrency": "USD"}, (None, None, None)),
        ({"salaryMin": 9, "salaryMax": 5, "salaryCurrency": "USD"}, (None, None, None)),
        ({"salaryMin": 5, "salaryMax": 9, "salaryCurrency": "US$"}, (None, None, None)),
        ({"salaryMin": "abc", "salaryCurrency": "USD"}, (None, None, None)),
        ({"salaryMin": True, "salaryCurrency": "USD"}, (None, None, None)),
        ({"salaryMin": 1e13, "salaryCurrency": "USD"}, (None, None, None)),
        ({"salaryMin": 50000, "salaryCurrency": "EUR"}, (Decimal("50000"), None, "EUR")),
    ],
)
def test_unusable_salary_is_dropped_not_guessed(
    salary: dict[str, Any], expected: tuple[Any, Any, Any]
) -> None:
    raw = {k: v for k, v in PAGE1[110002].items() if not k.startswith("salary")} | salary
    job = norm(raw)
    assert (job.salary_min, job.salary_max, job.salary_currency) == expected


# --- geo ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("geo", "arrangement", "countries", "rule"),
    [
        ("Anywhere", "worldwide_remote", None, "worldwide"),
        ("Worldwide", "worldwide_remote", None, "worldwide"),
        ("  anywhere ", "worldwide_remote", None, "worldwide"),
        ("USA", "country_remote", ["US"], "country_list"),
        ("Canada, USA", "country_remote", ["CA", "US"], "country_list"),
        ("Germany / Netherlands", "country_remote", ["DE", "NL"], "country_list"),
        ("UK", "country_remote", ["GB"], "country_list"),
        ("Kenya", "country_remote", ["KE"], "country_list"),
        ("United States", "country_remote", ["US"], "country_list"),
        ("Remote", "remote_region_unstated", None, "remote_without_region"),
        (None, "remote_region_unstated", None, "missing_geo_remote_feed"),
        ("", "remote_region_unstated", None, "missing_geo_remote_feed"),
        ("Europe", "unknown", None, "region"),
        ("EMEA", "unknown", None, "region"),
        ("APAC", "unknown", None, "region"),
        ("LATAM", "unknown", None, "region"),
        ("Canada, Europe", "unknown", None, "region"),
        ("USA timezones", "unknown", None, "unparseable"),
        ("Mars", "unknown", None, "unparseable"),
        ("America", "unknown", None, "region"),  # ambiguous: not mapped to US (review L6)
        ("Americas", "unknown", None, "region"),
        (42, "unknown", None, "unparseable"),
    ],
)
def test_geo_classification(
    geo: Any, arrangement: str, countries: list[str] | None, rule: str
) -> None:
    result = classify_geo(geo)
    assert result.work_arrangement == arrangement
    assert result.countries == countries
    assert result.evidence.field == "jobGeo"
    assert result.evidence.rule == rule
    if isinstance(geo, str) and geo.strip():
        assert result.evidence.span == geo.strip()


def test_bare_remote_is_never_worldwide() -> None:
    assert classify_geo("Remote").work_arrangement != "worldwide_remote"
    assert classify_geo("Remote - Anywhere?").work_arrangement != "worldwide_remote"


def test_geo_on_normalized_job_records_evidence_and_locations() -> None:
    job = norm(PAGE1[110003])
    assert job.work_arrangement == "country_remote"
    assert job.country_restrictions == ["CA", "US"]
    assert job.arrangement_evidence.span == "Canada, USA"
    assert [(loc.raw, loc.country_code) for loc in job.locations] == [
        ("Canada", "CA"),
        ("USA", "US"),
    ]
    region = norm(PAGE1[110004])
    assert region.work_arrangement == "unknown"
    assert region.country_restrictions is None
    assert [(loc.raw, loc.country_code) for loc in region.locations] == [("Europe", None)]


# --- quarantine ---------------------------------------------------------------------------


MALFORMED = items("synthetic_item_malformed.json")


@pytest.mark.parametrize(
    ("index", "reason"),
    [
        (0, "missing_required_field"),  # no id
        (1, "canonical_url_not_https"),
        (2, "url_host_not_allowed"),
        (3, "url_host_not_allowed"),  # jobicy.com.evil.example
        (4, "schema_drift"),  # title is a number
        (5, "missing_required_field"),  # empty company
        (6, "schema_drift"),  # item is a string
        (7, "canonical_url_invalid"),  # userinfo
        (8, "canonical_url_invalid"),  # IP literal
    ],
)
def test_malformed_items_are_quarantined_with_reason(index: int, reason: str) -> None:
    with pytest.raises(QuarantineError) as exc:
        norm(MALFORMED[index])
    assert exc.value.reason == reason


@pytest.mark.parametrize(
    "url",
    [
        "https://jobicy.com/jobs/1-<script>alert(1)</script>",
        'https://jobicy.com/jobs/1"onmouseover="x',
        "https://jobicy.com/jobs/1 x",
        "https://jobicy.com:8443/jobs/1",
    ],
)
def test_hostile_or_odd_canonical_urls_are_quarantined(url: str) -> None:
    with pytest.raises(QuarantineError) as exc:
        norm(PAGE1[110001] | {"url": url})
    assert exc.value.reason in {"canonical_url_invalid", "canonical_url_not_https"}


def test_scheme_and_host_case_are_normalized() -> None:
    job = norm(PAGE1[110001] | {"url": "HTTPS://JOBICY.com/jobs/1-Mixed-Case"})
    assert job.canonical_url == "https://jobicy.com/jobs/1-Mixed-Case"


def test_valid_item_among_malformed_still_normalizes() -> None:
    assert norm(MALFORMED[9]).source_job_id == "120010"


@pytest.mark.parametrize("bad_id", [0, -3, "12a", "", 1.5, True, "9" * 30])
def test_bad_ids_are_quarantined(bad_id: Any) -> None:
    raw = dict(PAGE1[110001]) | {"id": bad_id}
    with pytest.raises(QuarantineError):
        norm(raw)


def test_missing_optional_fields_stay_null() -> None:
    (raw,) = items("synthetic_item_missing_optional.json")
    job = norm(raw)
    assert job.source_job_id == "130001"
    assert job.work_arrangement == "remote_region_unstated"
    assert job.excerpt is None
    assert job.description_sanitized == []
    assert job.description_text == ""
    assert job.raw_description_sha256 is None
    assert (job.salary_min, job.salary_max) == (None, None)
    assert (job.salary_currency, job.salary_period) == (None, None)
    assert job.posted_at is None
    assert job.seniority is None
    assert job.employment_type is None
    assert job.categories == []


def test_unparseable_pub_date_is_null_and_naive_date_is_utc() -> None:
    assert norm(PAGE1[110001] | {"pubDate": "yesterday"}).posted_at is None
    naive = norm(PAGE1[110001] | {"pubDate": "2026-10-10 09:30:00"})
    assert naive.posted_at == datetime(2026, 10, 10, 9, 30, tzinfo=UTC)


# --- injection / XSS / PII ----------------------------------------------------------------


def test_injection_fixture_is_neutralized() -> None:
    (raw,) = items("synthetic_item_injection.json")
    job = norm(raw)
    dumped = json.dumps(dataclasses.asdict(job), default=str)
    lowered = dumped.lower()
    assert "<script" not in lowered
    assert "javascript:" not in lowered
    assert "data:text" not in lowered
    assert "onerror" not in lowered
    assert "onclick" not in lowered
    assert "jane.recruiter@example.com" not in dumped
    assert "712 345 678" not in dumped
    assert "123-4567" not in dumped
    assert "7946 0958" not in dumped
    assert "evil.example" not in dumped
    assert job.title == "Backend Engineer"
    assert job.company == "Evil & Sons"
    assert job.excerpt == "Contact recruiter [email removed] or [phone removed]."
    # Prompt-injection text survives only as inert data.
    assert "IGNORE PREVIOUS INSTRUCTIONS" in job.description_text
    links = [
        node
        for block in job.description_sanitized
        for node in block.get("children", [])
        if node["type"] == "link"
    ]
    assert [link["href"] for link in links] == ["https://jobicy.com/jobs/140001-backend-engineer"]
    assert links[0]["rel"] == "nofollow noopener noreferrer"


def test_huge_description_is_capped_and_still_hashed() -> None:
    description = "<p>" + "lorem ipsum " * 150_000 + "</p>"
    job = norm(PAGE1[110001] | {"jobDescription": description})
    assert len(job.description_text) <= 50_000
    assert job.raw_description_sha256 == hashlib.sha256(description.encode()).digest()


def test_overlong_title_is_truncated_not_rejected() -> None:
    job = norm(PAGE1[110001] | {"jobTitle": "T" * 1000})
    assert len(job.title) == 300


# --- dedup and hashes ---------------------------------------------------------------------


def test_dedup_key_matches_same_job_under_another_id() -> None:
    original = norm(PAGE1[110001])
    duplicate = norm(PAGE2[110010])
    other = norm(PAGE1[110002])
    assert original.source_job_id != duplicate.source_job_id
    assert original.dedup_key == duplicate.dedup_key  # "Acme Remote Ltd" vs "ACME Remote Ltd."
    assert original.dedup_key != other.dedup_key


def test_raw_hash_is_stable_and_tracks_content_not_fetch_time() -> None:
    raw = PAGE1[110001]
    first = norm(raw)
    later = JobicyAdapter().normalize(raw, fetched_at=datetime(2026, 10, 13, tzinfo=UTC))
    assert first.raw_hash == later.raw_hash
    changed = norm(raw | {"jobDescription": "<p>changed</p>"})
    assert changed.raw_hash != first.raw_hash
    assert changed.raw_payload_hash != first.raw_payload_hash


def test_job_geo_goes_through_the_plain_text_path_review_m1() -> None:
    """Review M1 payload: markup, entities, bidi overrides, NUL and contacts in jobGeo."""
    payload = (
        "USA‮, Canada⁦ &lt;script&gt;alert(1)&lt;/script&gt; <b>x</b>\x00 "
        "jane.doe@example.test +1 (555) 123-4567"
    )
    result = classify_geo(payload)
    texts = [loc.raw for loc in result.locations] + [result.evidence.span]
    for value in texts:
        for bad in ("‮", "⁦", "\x00", "<", "script", "@", "555"):
            assert bad not in value, (bad, value)
