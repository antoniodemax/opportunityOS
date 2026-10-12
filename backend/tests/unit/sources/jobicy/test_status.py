"""Jobicy /status batch check: active, closed, unknown; absence never means closed."""

from __future__ import annotations

import pytest
from app.sources.jobicy import STATUS_URL, JobicyAdapter

from tests.unit.sources.jobicy.helpers import ScriptedJobicy

IDS = ["110001", "110002", "110003", "110004", "110005"]


def test_status_values_map_and_unknowns_stay_unknown() -> None:
    jobicy = ScriptedJobicy(["synthetic_status_active_closed_unknown.json"])
    with jobicy.client() as http:
        result = JobicyAdapter().check_status(http, IDS)
    assert result.deferred is False
    assert result.statuses == {
        "110001": "active",
        "110002": "closed",
        "110003": "unknown",
        "110004": "unknown",  # unrecognized value
        "110005": "unknown",  # absent from the response: NOT closed
    }
    (request,) = jobicy.requests
    assert request.method == "GET"
    assert str(request.url).split("?")[0].endswith("/api/v2/remote-jobs/status")
    assert STATUS_URL == "https://jobicy.com/api/v2/remote-jobs/status"
    assert request.url.params["ids"] == ",".join(IDS)


def test_status_429_defers_and_marks_nothing_closed() -> None:
    jobicy = ScriptedJobicy(["synthetic_429_retry_after_seconds.json"])
    with jobicy.client() as http:
        result = JobicyAdapter().check_status(http, IDS)
    assert result.deferred is True
    assert result.retry_after_s == 120.0
    assert set(result.statuses.values()) == {"unknown"}


def test_status_server_error_marks_nothing_closed() -> None:
    jobicy = ScriptedJobicy(["synthetic_500_server_error.json"])
    with jobicy.client() as http:
        result = JobicyAdapter().check_status(http, IDS)
    assert set(result.statuses.values()) == {"unknown"}
    assert result.error == "http_500"


@pytest.mark.parametrize("ids", [[], [str(i) for i in range(1, 102)], ["1", "x"], ["1,2"]])
def test_status_batch_is_validated(ids: list[str]) -> None:
    jobicy = ScriptedJobicy([])
    with jobicy.client() as http, pytest.raises(ValueError, match="ids"):
        JobicyAdapter().check_status(http, ids)
    assert jobicy.requests == []
