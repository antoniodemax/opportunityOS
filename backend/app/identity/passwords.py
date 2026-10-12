"""Argon2id password hashing behind a global semaphore (P1-T09 acceptance 2; SEC-AUTH-09).

Parameters are at the OWASP floor or above (19 MiB, 2 iterations, parallelism 1). Every hash
and verification acquires ``PasswordHasher``'s bounded semaphore (2-4 slots), so a burst of
registrations or logins never runs more concurrent Argon2 computations than the slot count.
Route handlers that call it are synchronous (FastAPI runs them in its worker threads), never
on the event loop; ``/healthz`` is an ``async`` route and so never waits for a worker thread.

The dummy hash used for unknown users and for the non-``created`` registration branches is made
with the SAME parameters at start-up, so every branch does equal work.

Password rules (FR-AUTH-1): 12-128 characters, not on the local common-password list
(``backend/data/common_passwords.txt``).
"""

from __future__ import annotations

import secrets
import threading
from functools import lru_cache
from pathlib import Path
from typing import Final

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

TIME_COST: Final = 2
MEMORY_COST_KIB: Final = 19 * 1024
PARALLELISM: Final = 1
MIN_LENGTH: Final = 12
MAX_LENGTH: Final = 128

_COMMON_FILE = Path(__file__).resolve().parents[2] / "data" / "common_passwords.txt"


@lru_cache(maxsize=1)
def _common_passwords() -> frozenset[str]:
    try:
        lines = _COMMON_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:  # pragma: no cover - the file ships with the image
        return frozenset()
    return frozenset(
        line.strip().lower() for line in lines if line.strip() and not line.startswith("#")
    )


def password_problem(password: str) -> str | None:
    """A stable reason code, or None when the password is acceptable."""
    if len(password) < MIN_LENGTH:
        return "too_short"
    if len(password) > MAX_LENGTH:
        return "too_long"
    if password.strip().lower() in _common_passwords():
        return "too_common"
    return None


class PasswordHasher:
    def __init__(self, concurrency: int = 3) -> None:
        if not 2 <= concurrency <= 4:
            raise ValueError("concurrency must be 2-4 (SEC-AUTH-09)")
        self.slots = concurrency
        self._semaphore = threading.BoundedSemaphore(concurrency)
        self._hash = PasswordHash(
            (
                Argon2Hasher(
                    time_cost=TIME_COST, memory_cost=MEMORY_COST_KIB, parallelism=PARALLELISM
                ),
            )
        )
        self._lock = threading.Lock()
        self.active = 0  # observed by tests (never exceeds ``slots``)
        self.peak = 0
        self.dummy_hash = self._hash.hash(secrets.token_urlsafe(32))

    def _enter(self) -> None:
        self._semaphore.acquire()
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)

    def _exit(self) -> None:
        with self._lock:
            self.active -= 1
        self._semaphore.release()

    def hash(self, password: str) -> str:
        self._enter()
        try:
            return self._hash.hash(password)
        finally:
            self._exit()

    def verify(self, password: str, encoded: str | None) -> bool:
        """Verify against ``encoded``, or against the dummy hash when it is None (equal work)."""
        self._enter()
        try:
            target = encoded if encoded is not None else self.dummy_hash
            try:
                ok = self._hash.verify(password, target)
            except Exception:  # malformed stored hash: fail closed
                ok = False
            return ok and encoded is not None
        finally:
            self._exit()

    def burn(self, password: str) -> None:
        """Equal-work branch: one hash with identical parameters, result discarded."""
        self.hash(password)
