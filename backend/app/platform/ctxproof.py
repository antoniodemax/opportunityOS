"""Context proofs ``p_ctx`` (P1-T10 acceptance 0; DATABASE_SCHEMA 2.5, H-1, N-2, L-c).

A proof is ``HMAC-SHA256(K_gate[key_id], msg)`` over

    msg = "oos-ctx-v1" || F(key_id) || F(op) || F(user_id) || F(session_id) || F(reauth_at)
          || F(subject) || F(exp)
    F(x) = uint32_be(len(b)) || b, b = UTF-8 of the field's text form; absent = "";
    subject = F(c1) || F(c2) || ...  (empty list = empty string)

and is checked in SQL by ``public.ctx_verify`` (gate_owner). ``tests/vectors/ctx_proof_v1.json``
fixes the encoding for both sides.

Minting source (N-2): ONLY the in-memory principal. ``mint`` takes the immutable
``RequestContext`` built from the ``session_lookup`` row (its ``reauth_at`` may only be replaced by
the value ``session_set_reauth`` returned in the same request), or a ``PresessionBinding`` built
from the request body (and, for ``session_create``, the user id ``auth_lookup_user`` returned in
the same login request). This module never reads a GUC and never touches the database (a static
test asserts that it imports no database module and contains no GUC-reading call).

Proofs are sent only as bound parameters and are never logged (``CtxProof.__repr__`` redacts).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final

from app.platform.tenancy import RequestContext

PREFIX: Final = b"oos-ctx-v1"
VALIDITY: Final = timedelta(seconds=60)
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
KEY_BYTES: Final = 32

# SQL for a proof argument; bind the three values from ``CtxProof.params``.
SQL_ARG: Final = (
    "ROW(CAST(:ctx_key_id AS smallint), CAST(:ctx_exp AS timestamptz), "
    "CAST(:ctx_mac AS bytea))::public.ctx_proof"
)


def field_bytes(value: bytes) -> bytes:
    return len(value).to_bytes(4, "big") + value


def _text(value: str) -> bytes:
    return field_bytes(value.encode("utf-8"))


def micros(value: datetime) -> int:
    """Integer microseconds since the epoch (exact, no float)."""
    if value.tzinfo is None:
        raise ValueError("aware datetime required")
    return (value - _EPOCH) // timedelta(microseconds=1)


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
    if key_id < 0 or exp_s < 0 or (reauth_at_us is not None and reauth_at_us < 0):
        raise ValueError("numeric fields are unsigned decimal")
    if any(c == "" for c in subject):
        raise ValueError("present subject components are never empty")
    subject_bytes = b"".join(_text(c) for c in subject)
    return (
        PREFIX
        + _text(str(key_id))
        + _text(op)
        + _text(user_id or "")
        + _text(session_id or "")
        + _text("" if reauth_at_us is None else str(reauth_at_us))
        + field_bytes(subject_bytes)
        + _text(str(exp_s))
    )


def mac(key: bytes, msg: bytes) -> bytes:
    if len(key) != KEY_BYTES:
        raise ValueError("K_gate is 32 bytes")
    return hmac.new(key, msg, hashlib.sha256).digest()


@dataclass(frozen=True, slots=True)
class PresessionBinding:
    """Principal of a presession op: ids computed in this request (never from a GUC)."""

    user_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class CtxProof:
    key_id: int
    exp: datetime
    mac: bytes = field(repr=False)

    def params(self) -> dict[str, object]:
        return {"ctx_key_id": self.key_id, "ctx_exp": self.exp, "ctx_mac": self.mac}

    def __repr__(self) -> str:
        return "CtxProof(<redacted>)"


def parse_key(spec: str) -> tuple[int, bytes]:
    """``"<key_id>:<64 hex chars>"`` -> (key_id, 32-byte key). Raises ValueError."""
    key_id_text, sep, hex_key = spec.strip().partition(":")
    if not sep or not key_id_text.isdigit():
        raise ValueError("invalid K_GATE value")
    key_id = int(key_id_text)
    if not 1 <= key_id <= 32767:
        raise ValueError("invalid K_GATE key id")
    try:
        key = bytes.fromhex(hex_key)
    except ValueError:
        raise ValueError("invalid K_GATE key") from None
    if len(key) != KEY_BYTES:
        raise ValueError("invalid K_GATE key length")
    return key_id, key


def ephemeral_key(key_id: int = 1) -> str:
    """Local-only fallback (development/test): proofs will not verify against the database
    until the owner CLI installs a real key (``python -m app.cli gate-key rotate``)."""
    return f"{key_id}:{secrets.token_hex(KEY_BYTES)}"


class Minter:
    """Holds K_GATE_CURRENT (API process only) and mints proofs from in-memory principals."""

    __slots__ = ("_key", "_key_id", "_now")

    def __init__(self, key_spec: str, *, now: Callable[[], datetime] | None = None) -> None:
        self._key_id, self._key = parse_key(key_spec)
        self._now = now or (lambda: datetime.now(UTC))

    @property
    def key_id(self) -> int:
        return self._key_id

    def mint(
        self,
        op: str,
        principal: RequestContext | PresessionBinding,
        subject: Sequence[str] = (),
    ) -> CtxProof:
        if isinstance(principal, RequestContext):
            user_id: uuid.UUID | None = principal.user_id
            session_id: uuid.UUID | None = principal.session_id
            reauth = principal.reauth_at
        elif isinstance(principal, PresessionBinding):
            user_id, session_id, reauth = principal.user_id, principal.session_id, None
        else:  # pragma: no cover - typed callers only
            raise TypeError("principal must be a RequestContext or PresessionBinding")
        exp_s = int(self._now().timestamp() + VALIDITY.total_seconds())
        msg = message(
            key_id=self._key_id,
            op=op,
            user_id=None if user_id is None else str(user_id),
            session_id=None if session_id is None else str(session_id),
            reauth_at_us=None if reauth is None else micros(reauth),
            subject=tuple(subject),
            exp_s=exp_s,
        )
        return CtxProof(
            key_id=self._key_id,
            exp=datetime.fromtimestamp(exp_s, tz=UTC),
            mac=mac(self._key, msg),
        )

    def __repr__(self) -> str:
        return "Minter(<redacted>)"
