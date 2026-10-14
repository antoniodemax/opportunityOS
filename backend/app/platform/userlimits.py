"""Per-user request limits (review M3; API_SPEC 1.7 R-READ, R-SEARCH, R-WRITE).

Counts go through the increment-only definer ``rate_limit_hit`` (scopes ``read``, ``search``
and ``write`` are in the fixed DATABASE_SCHEMA 3.5 list), keyed by HMAC(limiter pepper, user id).
Each hit runs in its OWN short transaction before the work, so a request that later fails
still counts and the counter never shares the request's rollback. Over the limit -> 429
``RATE_LIMITED`` with ``Retry-After``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.platform.db import transaction
from app.platform.errors import RateLimited
from app.platform.ratelimit import limiter_key


@dataclass(frozen=True)
class UserLimit:
    scope: str
    max_hits: int
    window_s: int


READ: Final = UserLimit("read", 300, 60)  # R-READ: authenticated GETs
SEARCH: Final = UserLimit("search", 60, 60)  # R-SEARCH: GET /jobs with q or fit_desc
WRITE: Final = UserLimit("write", 120, 60)  # R-WRITE: authenticated unsafe methods

_HIT = text(
    "SELECT public.rate_limit_hit(:scope, :key, "
    "pg_catalog.to_timestamp(pg_catalog.floor(EXTRACT(EPOCH FROM pg_catalog.clock_timestamp()) "
    "/ :w) * :w), pg_catalog.make_interval(secs => :w))"
)
_EPOCH_NOW = text("SELECT EXTRACT(EPOCH FROM pg_catalog.clock_timestamp())")


def user_key(pepper: str, limit: UserLimit, user_id: object) -> bytes:
    return limiter_key(pepper, f"user:{limit.scope}", str(user_id))


def enforce(factory: sessionmaker[Session], key: bytes, limit: UserLimit) -> None:
    with transaction(factory) as session:
        count = int(
            session.execute(
                _HIT, {"scope": limit.scope, "key": key, "w": limit.window_s}
            ).scalar_one()
        )
        now = float(session.execute(_EPOCH_NOW).scalar_one())
    if count > limit.max_hits:
        retry = max(1, math.ceil(limit.window_s - (now % limit.window_s)))
        raise RateLimited(headers={"Retry-After": str(retry)})


def enforce_for_user(
    factory: sessionmaker[Session], pepper: str, limit: UserLimit, user_id: object
) -> None:
    """Count one hit for ``user_id`` under ``limit`` (HMAC-keyed); 429 when over."""
    enforce(factory, user_key(pepper, limit, user_id), limit)
