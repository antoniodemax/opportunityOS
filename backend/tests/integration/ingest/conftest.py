"""Socket guard for ingestion tests (P1-T17 "no network access performed anywhere").

Python-level DNS and socket connects raise, so a test that would reach the real Jobicy API
fails loudly. The database driver (libpq, C) does not use Python sockets and is unaffected.
"""

from __future__ import annotations

import socket

import pytest


class NetworkBlocked(AssertionError):
    pass


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise NetworkBlocked("network access attempted in an ingestion test")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
