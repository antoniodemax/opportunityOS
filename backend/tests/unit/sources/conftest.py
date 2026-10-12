"""Socket guard for source tests (P1-T16 acceptance 4, TEST_STRATEGY section on socket guard).

Every test in this directory runs with outbound networking disabled: DNS lookups and socket
connects raise, so a test that would reach the real Jobicy API (ingestion is not authorized,
D-001/B-03) fails loudly instead of silently calling the network. All HTTP goes through
`httpx.MockTransport` and a fake resolver.
"""

from __future__ import annotations

import socket

import pytest


class NetworkBlocked(AssertionError):
    pass


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise NetworkBlocked(f"network access attempted in a source unit test: {args!r}")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
