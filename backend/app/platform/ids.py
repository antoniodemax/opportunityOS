"""Identifier generation. Request ids are ULIDs (API_SPEC 1.5: "01J...")."""

from __future__ import annotations

import re
import secrets
import uuid

from app.platform.clock import Clock, SystemClock

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")


def new_ulid(clock: Clock | None = None) -> str:
    """26-char Crockford base32: 48-bit ms timestamp + 80 random bits."""
    now_ms = (clock or SystemClock()).time_ms()
    value = ((now_ms & ((1 << 48) - 1)) << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def new_uuid() -> str:
    return str(uuid.uuid4())


def is_safe_request_id(candidate: str) -> bool:
    return _SAFE_REQUEST_ID.fullmatch(candidate) is not None
