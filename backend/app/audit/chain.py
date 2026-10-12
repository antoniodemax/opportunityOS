"""Audit hash-chain encoding and verification (DATABASE_SCHEMA 6.2; ADR 0006 item 7).

The database core ``public.audit_chain_append`` (migration 0002_audit_queue) computes
``event_hash = SHA-256(prev_hash || message)`` with::

    message = "oos-audit-v1" || F(scope) || F(seq) || F(occurred_at_us) || F(actor_type)
              || F(actor_ref) || F(action) || F(subject_type) || F(subject_id) || F(outcome)
              || F(reason_code) || F(details)
    F(x)    = uint32_be(len(b)) || b     (b = UTF-8 text form; an absent value is "")
    details = for each key in bytewise order: F(key) || F(tag ":" value), tag s|i|b

the same length-prefixed rule as the context proof (DATABASE_SCHEMA 2.5), so no field can
shift into its neighbour. This module mirrors it so ``verify_chain`` can recompute every row.
"""

from __future__ import annotations

import hashlib
import re
import struct
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

DOMAIN = b"oos-audit-v1"
ZERO_HASH = bytes(32)

# Allowed ``details`` keys: ids, hash prefixes, counts and codes only (6.2). Mirrors
# DETAIL_KEYS in migrations/versions/0002_audit_queue.py (the database is authoritative).
DETAIL_KEYS: frozenset[str] = frozenset(
    {
        "application_id",
        "approval_id",
        "attempts",
        "count",
        "deletion_request_id",
        "error_code",
        "from_status",
        "hash_prefix",
        "job_id",
        "job_type",
        "ok",
        "report_id",
        "request_id",
        "session_id",
        "source_id",
        "template",
        "to_status",
        "version_id",
    }
)
MAX_DETAIL_KEYS = 16
_VALUE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_MAX_INT = 10**15 - 1

DetailValue = str | int | bool


@dataclass(frozen=True)
class AuditEvent:
    scope: str
    seq: int
    occurred_at: datetime
    actor_type: str
    actor_ref: uuid.UUID | None
    action: str
    subject_type: str | None
    subject_id: uuid.UUID | None
    outcome: str
    reason_code: str | None
    details: Mapping[str, DetailValue]
    prev_hash: bytes
    event_hash: bytes


@dataclass(frozen=True)
class Head:
    last_seq: int
    last_hash: bytes


@dataclass(frozen=True)
class VerifyResult:
    scope: str
    ok: bool
    checked: int
    first_bad_seq: int | None = None
    reason: str | None = None


def validate_details(details: Mapping[str, Any]) -> dict[str, DetailValue]:
    """Reject free text, personal content and unknown keys before any SQL (6.2)."""
    if len(details) > MAX_DETAIL_KEYS:
        raise ValueError("audit details: too many keys")
    clean: dict[str, DetailValue] = {}
    for key, value in details.items():
        if key not in DETAIL_KEYS:
            raise ValueError("audit details: key not allowed")
        if isinstance(value, bool):
            clean[key] = value
        elif isinstance(value, int):
            if abs(value) > _MAX_INT:
                raise ValueError("audit details: integer out of range")
            clean[key] = value
        elif isinstance(value, str) and _VALUE.fullmatch(value):
            clean[key] = value
        else:
            raise ValueError("audit details: value not allowed")
    return clean


def _f(value: bytes) -> bytes:
    return struct.pack(">I", len(value)) + value


def _typed(value: DetailValue) -> str:
    if isinstance(value, bool):
        return "b:" + ("true" if value else "false")
    if isinstance(value, int):
        return f"i:{value}"
    return f"s:{value}"


def canonical_details(details: Mapping[str, DetailValue]) -> bytes:
    out = b""
    for key in sorted(details, key=lambda k: k.encode("utf-8")):
        out += _f(key.encode("utf-8")) + _f(_typed(details[key]).encode("utf-8"))
    return out


def epoch_micros(value: datetime) -> int:
    return (value - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def _text(value: object | None) -> bytes:
    return b"" if value is None else str(value).encode("utf-8")


def message(event: AuditEvent) -> bytes:
    fields: Sequence[object | None] = (
        event.scope,
        event.seq,
        epoch_micros(event.occurred_at),
        event.actor_type,
        event.actor_ref,
        event.action,
        event.subject_type,
        event.subject_id,
        event.outcome,
        event.reason_code,
    )
    out = DOMAIN + b"".join(_f(_text(v)) for v in fields)
    return out + _f(canonical_details(event.details))


def event_hash(event: AuditEvent) -> bytes:
    return hashlib.sha256(event.prev_hash + message(event)).digest()


def verify_events(scope: str, events: Iterable[AuditEvent], head: Head | None) -> VerifyResult:
    """Walk one chain in ``seq`` order; the head must match the last row (6.2 Verification)."""
    prev = ZERO_HASH
    expected_seq = 1
    checked = 0
    for event in events:
        if event.seq != expected_seq:
            return VerifyResult(scope, False, checked, event.seq, "seq_gap")
        if event.prev_hash != prev:
            return VerifyResult(scope, False, checked, event.seq, "prev_hash_mismatch")
        if event_hash(event) != event.event_hash:
            return VerifyResult(scope, False, checked, event.seq, "hash_mismatch")
        prev = event.event_hash
        expected_seq += 1
        checked += 1
    if head is None:
        if checked:
            return VerifyResult(scope, False, checked, None, "head_missing")
        return VerifyResult(scope, True, 0)
    if head.last_seq != checked or (checked and head.last_hash != prev):
        return VerifyResult(scope, False, checked, None, "head_mismatch")
    return VerifyResult(scope, True, checked)


_EVENTS_SQL = text(
    "SELECT scope, seq, occurred_at, actor_type, actor_ref, action, subject_type, subject_id, "
    "outcome, reason_code, details, prev_hash, event_hash FROM public.audit_events "
    "WHERE scope = :scope ORDER BY seq"
)
_HEAD_SQL = text("SELECT last_seq, last_hash FROM public.audit_chain_heads WHERE scope = :scope")


def _row_event(row: Any) -> AuditEvent:
    return AuditEvent(
        scope=row.scope,
        seq=int(row.seq),
        occurred_at=row.occurred_at,
        actor_type=row.actor_type,
        actor_ref=row.actor_ref,
        action=row.action,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        outcome=row.outcome,
        reason_code=row.reason_code,
        details=dict(row.details),
        prev_hash=bytes(row.prev_hash),
        event_hash=bytes(row.event_hash),
    )


def verify_chain(conn: Connection | Session, scope: str) -> VerifyResult:
    """Recompute every row of ``scope`` from the database (read-only; any app role)."""
    events = [_row_event(r) for r in conn.execute(_EVENTS_SQL, {"scope": scope})]
    head_row = conn.execute(_HEAD_SQL, {"scope": scope}).first()
    head = None if head_row is None else Head(int(head_row[0]), bytes(head_row[1]))
    return verify_events(scope, events, head)


def list_scopes(conn: Connection | Session) -> list[str]:
    rows = conn.execute(
        text(
            "SELECT scope FROM public.audit_chain_heads UNION "
            "SELECT DISTINCT scope FROM public.audit_events ORDER BY 1"
        )
    )
    return [str(r[0]) for r in rows]
