"""Retry policy and ``last_error`` format (ADR 0005; DATABASE_SCHEMA 6.1, 6.3; SEC-LOG-06)."""

from __future__ import annotations

import pytest
from app.queue import backoff
from app.queue.errors import JobError, PermanentJobError, format_last_error


def _max_rng(low: float, high: float) -> float:
    return high


def _min_rng(low: float, high: float) -> float:
    return low


@pytest.mark.parametrize(
    ("attempts", "ceiling"),
    [(1, 30.0), (2, 60.0), (3, 120.0), (4, 240.0), (7, 1920.0), (8, 3600.0), (30, 3600.0)],
)
def test_exponential_full_jitter_ceiling_and_cap(attempts: int, ceiling: float) -> None:
    assert backoff.retry_delay_seconds("send_email", attempts, "JOB_FAILED", _max_rng) == ceiling


def test_full_jitter_floor_is_one_second_never_zero() -> None:
    # run_at must move strictly forward past the guard's clock (DATABASE_SCHEMA 6.1 retry rule)
    assert backoff.retry_delay_seconds("send_email", 1, "JOB_FAILED", _min_rng) == 1.0


def test_jitter_draws_from_zero_to_ceiling() -> None:
    seen: list[tuple[float, float]] = []

    def spy(low: float, high: float) -> float:
        seen.append((low, high))
        return (low + high) / 2

    assert backoff.retry_delay_seconds("ingest", 3, "X", spy) == 60.0
    assert seen == [(0.0, 120.0)]


@pytest.mark.parametrize("code", ["NOT_ELIGIBLE", "RATE_LIMITED"])
def test_delete_account_waits_a_fixed_hour(code: str) -> None:
    for attempts in (1, 5, 29):
        assert backoff.retry_delay_seconds("delete_account", attempts, code, _min_rng) == 3600.0


def test_delete_account_other_errors_use_the_normal_backoff() -> None:
    assert backoff.retry_delay_seconds("delete_account", 1, "JOB_FAILED", _max_rng) == 30.0


def test_delay_never_exceeds_the_guard_cap() -> None:
    assert backoff.BACKOFF_CAP_S == 3600.0
    for attempts in range(1, 40):
        assert backoff.retry_delay_seconds("x", attempts, "X", _max_rng) <= 3600.0


class _SmtpConnectError(JobError):
    code = "EMAIL_SEND_FAILED"


def test_last_error_is_class_and_code_only() -> None:
    marker = "victim@example.invalid tok_SECRET"
    assert format_last_error(ValueError(marker)) == "ValueError:JOB_FAILED"
    assert format_last_error(_SmtpConnectError(marker)) == "_SmtpConnectError:EMAIL_SEND_FAILED"
    assert format_last_error(PermanentJobError(marker)) == "PermanentJobError:JOB_FAILED"


def test_last_error_refuses_unsafe_codes_and_names() -> None:
    class Weird(JobError):
        code = "has space; DROP"

    assert format_last_error(Weird("x")) == "Weird:JOB_FAILED"
    unicode_cls = type("Ünïcode", (Exception,), {})
    assert format_last_error(unicode_cls("x")) == "Exception:JOB_FAILED"
    long_cls = type("A" * 90, (Exception,), {})
    assert format_last_error(long_cls("x")) == "Exception:JOB_FAILED"


def test_job_error_code_can_be_set_per_instance() -> None:
    assert format_last_error(JobError("m", code="NOT_ELIGIBLE")) == "JobError:NOT_ELIGIBLE"
    assert JobError("m", code="NOT_ELIGIBLE").code == "NOT_ELIGIBLE"
