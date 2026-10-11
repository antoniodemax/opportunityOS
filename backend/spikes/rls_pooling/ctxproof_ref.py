"""Reference encoder/minter for the context proof (DATABASE_SCHEMA 2.5, L-c). Spike only.

P1-T10 owns the production module (``app/platform/ctxproof.py``, minting from the in-memory
``RequestContext``); this reference exists so the SQL ``ctx_verify`` prototype can be checked
byte for byte against an independent implementation of the same text.

msg = "oos-ctx-v1" || F(key_id) || F(op) || F(user_id) || F(session_id) || F(reauth_at)
      || F(subject) || F(exp)
F(x) = uint32_be(len(b)) || b, b = UTF-8 of the field's text form; absent = "" (length 0);
subject = F(c1) || F(c2) || ... (empty list = empty string).
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

PREFIX = b"oos-ctx-v1"


def field(value: bytes) -> bytes:
    return len(value).to_bytes(4, "big") + value


def _text(value: str) -> bytes:
    return field(value.encode("utf-8"))


def subject_bytes(components: Sequence[str]) -> bytes:
    return b"".join(_text(c) for c in components)


def message(
    *,
    key_id: int,
    op: str,
    user_id: str | None,
    session_id: str | None,
    reauth_at_us: int | None,
    subject: Sequence[str],
    exp_s: int,
) -> bytes:
    """``user_id``/``session_id`` are canonical lowercase UUID text (or None = absent)."""
    if key_id < 0 or exp_s < 0 or (reauth_at_us is not None and reauth_at_us < 0):
        raise ValueError("numeric fields are unsigned decimal")
    return (
        PREFIX
        + _text(str(key_id))
        + _text(op)
        + _text(user_id or "")
        + _text(session_id or "")
        + _text("" if reauth_at_us is None else str(reauth_at_us))
        + field(subject_bytes(subject))
        + _text(str(exp_s))
    )


def mac(key: bytes, msg: bytes) -> bytes:
    if len(key) != 32:
        raise ValueError("K_gate is 32 bytes")
    return hmac.new(key, msg, hashlib.sha256).digest()


@dataclass(frozen=True)
class Proof:
    key_id: int
    exp_s: int
    mac: bytes


def mint(
    key: bytes,
    *,
    key_id: int,
    op: str,
    exp_s: int,
    user_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    reauth_at_us: int | None = None,
    subject: Sequence[str] = (),
) -> Proof:
    msg = message(
        key_id=key_id,
        op=op,
        user_id=None if user_id is None else str(user_id),
        session_id=None if session_id is None else str(session_id),
        reauth_at_us=reauth_at_us,
        subject=subject,
        exp_s=exp_s,
    )
    return Proof(key_id=key_id, exp_s=exp_s, mac=mac(key, msg))
