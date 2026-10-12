"""Golden vectors and reproducibility (FR-MATCH-1.2, TEST_STRATEGY 7).

``tests/vectors/fit_v1.json`` pins inputs and the full expected output for algorithm ``fit-1``.
A change to any expected value requires a new ``algo_version`` and a new vector file; the old
file stays.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from app.matching import ALGO_VERSION, SalaryRange, Skill, WorkArrangement, match

from tests.unit.matching._build import job_from, profile_from

BACKEND = Path(__file__).resolve().parents[3]
VECTORS = BACKEND / "tests" / "vectors" / "fit_v1.json"


def _load() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(VECTORS.read_text(encoding="utf-8"))
    return data


def _all_canonical() -> list[str]:
    return [
        match(profile_from(v["profile"]), job_from(v["job"])).canonical_json()
        for v in _load()["vectors"]
    ]


def test_vector_file_shape() -> None:
    data = _load()
    assert data["algo_version"] == ALGO_VERSION
    assert len(data["vectors"]) >= 20
    ids = [v["id"] for v in data["vectors"]]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("vector", _load()["vectors"], ids=lambda v: v["id"])
def test_golden_vector(vector: dict[str, Any]) -> None:
    result = match(profile_from(vector["profile"]), job_from(vector["job"]))
    assert result.to_dict() == vector["expected"]


def test_repeat_100_times_byte_identical() -> None:
    first = _all_canonical()
    for _ in range(99):
        assert _all_canonical() == first


@pytest.mark.parametrize("seed", ["0", "1", "4242"])
def test_fresh_process_with_different_hash_seed(seed: str) -> None:
    script = (
        "import json,sys\n"
        "from tests.unit.matching.test_golden import _all_canonical\n"
        "sys.stdout.write(json.dumps(_all_canonical()))\n"
    )
    env = {**os.environ, "PYTHONHASHSEED": seed}
    out = subprocess.run(  # noqa: S603 - fixed interpreter and script, no external input
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout
    assert json.loads(out) == _all_canonical()


def _components(vector_id: str, **changes: Any) -> dict[str, Any]:
    (v,) = [v for v in _load()["vectors"] if v["id"] == vector_id]
    profile = profile_from(v["profile"])
    job = job_from(v["job"])
    p_changes = {k[2:]: val for k, val in changes.items() if k.startswith("p_")}
    j_changes = {k[2:]: val for k, val in changes.items() if k.startswith("j_")}
    result = match(dataclasses.replace(profile, **p_changes), dataclasses.replace(job, **j_changes))
    return {c.name: c for c in result.fit.components} | {"_elig": result.eligibility}


@pytest.mark.parametrize(
    ("changes", "expected_changed"),
    [
        ({"p_skills": (Skill("python"),)}, {"skills"}),
        ({"j_skills": ("python",)}, {"skills"}),
        ({"p_seniority": "junior"}, {"seniority"}),
        ({"j_seniority": "lead"}, {"seniority"}),
        ({"p_role_preferences": ("designer",)}, {"role"}),
        ({"j_title": "Product Designer"}, {"role"}),
        ({"p_work_arrangements": (WorkArrangement.ONSITE,)}, {"arrangement"}),
        ({"p_salary": SalaryRange(Decimal(200000), None, "USD", "year")}, {"salary"}),
        ({"j_salary": SalaryRange(Decimal(10), Decimal(20), "USD", "year")}, {"salary"}),
        ({"p_current_country": "KE"}, {"_elig"}),
        ({"p_sponsorship_needed": "yes"}, {"_elig"}),
        ({"j_country_restrictions": ("KE",)}, {"_elig"}),
        ({"j_required_languages": ("german",)}, {"_elig"}),
    ],
)
def test_single_input_mutation_changes_only_expected_parts(
    changes: dict[str, Any], expected_changed: set[str]
) -> None:
    base = _components("full-match-country-remote")
    mutated = _components("full-match-country-remote", **changes)
    changed = {k for k in base if base[k] != mutated[k]}
    assert changed == expected_changed


def test_no_sponsorship_needed_jobicy_style_vector_is_overall_eligible() -> None:
    (v,) = [v for v in _load()["vectors"] if v["id"] == "no-sponsorship-needed-worldwide-jobicy"]
    assert v["profile"]["sponsorship_needed"] == "no"
    assert v["job"]["work_arrangement"] == "worldwide_remote"
    assert v["job"].get("sponsorship_status", "unstated") == "unstated"
    assert v["expected"]["eligibility"]["overall"] == "eligible"


def test_short_common_words_vector_does_not_score_skills() -> None:
    (v,) = [v for v in _load()["vectors"] if v["id"] == "short-common-words-not-matched"]
    assert v["job"]["description_text"] == "Ready to go! R&D team. Plan C."
    (skills,) = [c for c in v["expected"]["fit"]["components"] if c["name"] == "skills"]
    assert skills["scored"] is False
    assert skills["value"] is None
