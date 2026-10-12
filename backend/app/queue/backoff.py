"""Retry delay: exponential backoff with full jitter and a cap (ADR 0005; DATABASE_SCHEMA 6.1).

``delay = max(1 s, uniform(0, min(cap, base * 2 ** (attempts - 1))))``. The cap equals the
worker guard's retry bound (``run_at`` at most one hour ahead), and the 1-second floor keeps
``run_at`` strictly ahead of the guard's ``clock_timestamp()``. ``delete_account`` retries
``NOT_ELIGIBLE`` / ``RATE_LIMITED`` with a fixed one-hour backoff (DATABASE_SCHEMA 6.3).
"""

from __future__ import annotations

from collections.abc import Callable

BACKOFF_BASE_S = 30.0
BACKOFF_CAP_S = 3600.0
MIN_DELAY_S = 1.0
FIXED_RETRY_S = 3600.0
FIXED_RETRY: dict[str, frozenset[str]] = {
    "delete_account": frozenset({"NOT_ELIGIBLE", "RATE_LIMITED"}),
}

Uniform = Callable[[float, float], float]


def retry_delay_seconds(job_type: str, attempts: int, code: str, uniform: Uniform) -> float:
    """Seconds until the next attempt; ``attempts`` is the number already made (>= 1)."""
    if code in FIXED_RETRY.get(job_type, frozenset()):
        return FIXED_RETRY_S
    exponent = max(attempts - 1, 0)
    ceiling = BACKOFF_CAP_S if exponent >= 20 else min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2**exponent)
    return min(BACKOFF_CAP_S, max(MIN_DELAY_S, uniform(0.0, ceiling)))
