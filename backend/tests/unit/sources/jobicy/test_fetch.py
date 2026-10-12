"""Jobicy fetch pass: traversal, caps, 400 restart, 429 deferral, rate limit, GET-only.

Everything runs against SYNTHETIC fixtures through the real SafeHttpClient and a mock
transport; the socket guard fails any real network use.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app.sources.adapter import PassResult
from app.sources.jobicy import (
    API_URL,
    BACKOFF_BASE_S,
    BACKOFF_CAP_S,
    MAX_PAGES_PER_PASS,
    MIN_PASS_INTERVAL_S,
    PAGE_SIZE,
    JobicyAdapter,
    backoff_delay,
    parse_retry_after,
)
from app.sources.safe_http import SafeHttpClient

from tests.unit.sources.jobicy.helpers import PUBLIC_IP, ScriptedJobicy

NOW = datetime(2026, 10, 12, 12, 28, 0, tzinfo=UTC)
PAGE1 = "synthetic_page1_normal.json"
PAGE2 = "synthetic_page2_continuation.json"


def run(
    script: list[str | httpx.Response], max_pages: int = MAX_PAGES_PER_PASS
) -> tuple[PassResult, ScriptedJobicy]:
    jobicy = ScriptedJobicy(script)
    adapter = JobicyAdapter(rng=random.Random(7), max_pages=max_pages)  # noqa: S311
    with jobicy.client() as http:
        result = adapter.fetch(http, now=NOW, last_pass_at=None)
    return result, jobicy


def test_constants_follow_the_register() -> None:
    assert API_URL == "https://jobicy.com/api/v2/remote-jobs"
    assert PAGE_SIZE == 200
    assert MIN_PASS_INTERVAL_S == 3600
    assert 1 <= MAX_PAGES_PER_PASS <= 50


def test_two_page_traversal_completes_with_get_only_to_allowlisted_host() -> None:
    result, jobicy = run([PAGE1, PAGE2])
    assert result.outcome == "complete"
    assert result.pages == 2
    assert len(result.items) == 10
    assert result.http_statuses == [200, 200]
    first, second = jobicy.requests
    for request in jobicy.requests:
        assert request.method == "GET"
        assert request.headers["host"] == "jobicy.com"
        assert request.url.host == PUBLIC_IP
        assert request.url.path == "/api/v2/remote-jobs"
        assert request.url.params["count"] == "200"
        assert "authorization" not in request.headers
    assert "cursor" not in first.url.params
    assert second.url.params["cursor"] == "c2ludGhldGljLWN1cnNvci1wYWdlMg"


def test_empty_page_completes() -> None:
    result, jobicy = run(["synthetic_page_empty.json"])
    assert result.outcome == "complete"
    assert result.items == []
    assert len(jobicy.requests) == 1


def test_page_cap_ends_pass_as_partial() -> None:
    result, jobicy = run([PAGE1], max_pages=1)
    assert result.outcome == "partial"
    assert len(result.items) == 8
    assert len(jobicy.requests) == 1


def test_400_on_continuation_restarts_traversal_once() -> None:
    result, jobicy = run([PAGE1, "synthetic_400_bad_cursor.json", PAGE1, PAGE2])
    assert result.outcome == "complete"
    assert result.restarted is True
    assert len(result.items) == 10  # restarted pass does not double the first page
    assert "cursor" not in jobicy.requests[2].url.params


def test_second_400_fails_the_pass() -> None:
    bad = "synthetic_400_bad_cursor.json"
    result, jobicy = run([PAGE1, bad, PAGE1, bad])
    assert result.outcome == "failed"
    assert result.error == "http_400"
    assert len(jobicy.requests) == 4


def test_400_on_first_page_fails_without_retry() -> None:
    result, jobicy = run(["synthetic_400_bad_cursor.json"])
    assert result.outcome == "failed"
    assert len(jobicy.requests) == 1


def test_429_with_retry_after_seconds_defers() -> None:
    result, jobicy = run([PAGE1, "synthetic_429_retry_after_seconds.json"])
    assert result.outcome == "deferred"
    assert result.retry_after_s == 120.0
    assert len(jobicy.requests) == 2  # no immediate retry
    assert len(result.items) == 8  # items already fetched are kept; pass is not "complete"


def test_429_with_retry_after_http_date_defers() -> None:
    result, _ = run(["synthetic_429_retry_after_http_date.json"])
    assert result.outcome == "deferred"
    assert result.retry_after_s == 120.0  # 12:30:00 GMT - 12:28:00


def test_429_without_retry_after_uses_capped_jittered_backoff() -> None:
    result, jobicy = run(["synthetic_429_no_retry_after.json"])
    assert result.outcome == "deferred"
    assert len(jobicy.requests) == 1
    assert result.retry_after_s is not None
    assert BACKOFF_BASE_S / 2 <= result.retry_after_s <= BACKOFF_BASE_S


def test_backoff_grows_is_capped_and_never_storms() -> None:
    rng = random.Random(1)  # noqa: S311
    delays = [backoff_delay(attempt, rng) for attempt in range(20)]
    assert all(d >= BACKOFF_BASE_S / 2 for d in delays)
    assert all(d <= BACKOFF_CAP_S for d in delays)
    assert max(delays[-5:]) > BACKOFF_CAP_S / 2  # reaches the cap region
    # A permanently rate-limited source is attempted only a handful of times per day.
    elapsed, attempts = 0.0, 0
    while elapsed < 24 * 3600:
        elapsed += backoff_delay(attempts, rng)
        attempts += 1
    assert attempts <= 12


def test_consecutive_deferrals_increase_delay() -> None:
    adapter = JobicyAdapter(rng=random.Random(3))  # noqa: S311
    delays = []
    for n in range(4):
        jobicy = ScriptedJobicy(["synthetic_429_no_retry_after.json"])
        with jobicy.client() as http:
            result = adapter.fetch(http, now=NOW, last_pass_at=None, consecutive_deferrals=n)
        assert result.retry_after_s is not None
        delays.append(result.retry_after_s)
    assert delays[3] > delays[0]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("120", 120.0),
        ("0", None),  # zero would mean "retry now": treated as absent -> backoff
        ("-5", None),
        ("abc", None),
        ("", None),
        ("Mon, 12 Oct 2026 12:30:00 GMT", 120.0),
        ("Mon, 12 Oct 2026 12:00:00 GMT", None),  # in the past
        ("999999999", 86_400.0),  # capped at 24 h
    ],
)
def test_parse_retry_after(value: str, expected: float | None) -> None:
    assert parse_retry_after(value, NOW) == expected


def test_min_pass_interval_blocks_early_pass_without_any_request() -> None:
    jobicy = ScriptedJobicy([])
    adapter = JobicyAdapter()
    with jobicy.client() as http:
        result = adapter.fetch(http, now=NOW, last_pass_at=NOW - timedelta(minutes=30))
    assert result.outcome == "rate_limited"
    assert result.retry_after_s == 1800.0
    assert jobicy.requests == []


def test_pass_allowed_exactly_after_min_interval() -> None:
    jobicy = ScriptedJobicy(["synthetic_page_empty.json"])
    with jobicy.client() as http:
        result = JobicyAdapter().fetch(http, now=NOW, last_pass_at=NOW - timedelta(hours=1))
    assert result.outcome == "complete"


def test_5xx_fails_and_health_is_degraded() -> None:
    adapter = JobicyAdapter()
    jobicy = ScriptedJobicy(["synthetic_500_server_error.json"])
    with jobicy.client() as http:
        result = adapter.fetch(http, now=NOW, last_pass_at=None)
    assert result.outcome == "failed"
    assert result.error == "http_500"
    assert adapter.health(result).status == "degraded"
    assert adapter.health(None).status == "unknown"


def test_transport_refusal_fails_the_pass() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    http = SafeHttpClient(
        ["jobicy.com"], resolver=lambda h, p: [PUBLIC_IP], transport=httpx.MockTransport(refuse)
    )
    result = JobicyAdapter().fetch(http, now=NOW, last_pass_at=None)
    assert result.outcome == "failed"
    assert result.error == "transport_error"


def test_blocked_dns_answer_fails_the_pass() -> None:
    http = SafeHttpClient(
        ["jobicy.com"],
        resolver=lambda h, p: ["169.254.169.254"],
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    result = JobicyAdapter().fetch(http, now=NOW, last_pass_at=None)
    assert result.outcome == "failed"
    assert result.error == "address_not_allowed"


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b'{"jobs": "nope"}', b'{"jobs": [], "nextCursor": 5}',
     b'{"jobs": [], "nextCursor": "' + b"x" * 600 + b'"}'],
)  # fmt: skip
def test_schema_drift_in_envelope_fails_the_pass(body: bytes) -> None:
    response = httpx.Response(200, stream=httpx.ByteStream(body))
    result, _ = run([response])
    assert result.outcome == "failed"
    assert result.error == "schema_drift"


def test_repeated_cursor_is_treated_as_drift_not_a_loop() -> None:
    result, jobicy = run([PAGE1, PAGE1])
    assert result.outcome == "failed"
    assert result.error == "cursor_repeated"
    assert len(jobicy.requests) == 2


def test_adapter_client_factory_is_bound_to_jobicy_only() -> None:
    from app.sources.jobicy import ALLOWED_HOSTS, LISTING_HOSTS, make_http_client

    assert frozenset({"jobicy.com"}) == ALLOWED_HOSTS
    assert frozenset({"jobicy.com"}) == LISTING_HOSTS
    client = make_http_client(resolver=lambda h, p: [PUBLIC_IP])
    try:
        assert client.allowed_hosts == ALLOWED_HOSTS
    finally:
        client.close()


def test_pass_result_documents_that_raw_items_are_never_persisted() -> None:
    from app.sources.adapter import PassResult as Result

    doc = Result.__doc__ or ""
    assert "never persist" in doc.lower()
    assert "T17" in doc


def test_fetch_documents_last_pass_at_semantics() -> None:
    doc = JobicyAdapter.fetch.__doc__ or ""
    assert "last_pass_at" in doc
    assert "any outcome" in doc
    assert "T17" in doc
