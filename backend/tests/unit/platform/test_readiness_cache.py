"""/readyz result cache (RG1 review L4): at most one database probe per TTL window."""

from __future__ import annotations

import pytest
from app.platform.migrate import READINESS_TTL_S, ReadinessProbe


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_ttl_is_between_one_and_two_seconds() -> None:
    assert 1.0 <= READINESS_TTL_S <= 2.0


def test_result_is_cached_within_ttl_and_refreshed_after() -> None:
    clock = FakeClock()
    results = iter([True, False])
    calls: list[object] = []

    def check(engine: object) -> bool:
        calls.append(engine)
        return next(results)

    probe = ReadinessProbe(None, check=check, clock=clock)
    assert probe.ready() is True
    clock.now += READINESS_TTL_S - 0.01
    assert probe.ready() is True
    assert len(calls) == 1
    clock.now += 0.02
    assert probe.ready() is False
    assert len(calls) == 2


def test_not_ready_is_cached_too() -> None:
    clock = FakeClock()
    calls: list[object] = []

    def check(engine: object) -> bool:
        calls.append(engine)
        return False

    probe = ReadinessProbe(None, check=check, clock=clock)
    for _ in range(50):
        assert probe.ready() is False
    assert len(calls) == 1


@pytest.mark.parametrize("ttl", [0.0, -1.0, 2.5])
def test_ttl_outside_range_rejected(ttl: float) -> None:
    with pytest.raises(ValueError, match="ttl"):
        ReadinessProbe(None, ttl_s=ttl)
