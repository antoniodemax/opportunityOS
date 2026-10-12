"""Audit hash chain encoding and pure verification (DATABASE_SCHEMA 6.2; ADR 0006 item 7).

The SQL core ``audit_chain_append`` and ``app.audit.chain`` must produce the same bytes; the DB
test (tests/integration/audit) recomputes every stored row in Python. This file pins the
encoding with an independent construction and a golden vector.
"""

from __future__ import annotations

import hashlib
import struct
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from app.audit import chain
from app.audit.chain import AuditEvent, Head, canonical_details, event_hash, verify_events

PRINCIPAL = uuid.UUID("2b0b7a4e-6f1c-4c39-9a51-7d1f0d3a9e11")
SUBJECT = uuid.UUID("9f3e1c2a-0b4d-4e6f-8a7b-1c2d3e4f5a6b")
WHEN = datetime(2026, 10, 11, 12, 30, 45, 123456, tzinfo=UTC)


def _f(value: bytes) -> bytes:
    return struct.pack(">I", len(value)) + value


def _independent_hash(prev: bytes) -> bytes:
    details = (
        _f(b"count")
        + _f(b"i:3")
        + _f(b"hash_prefix")
        + _f(b"s:0a1b2c3d4e5f6071")
        # keys are sorted bytewise: "count" < "hash_prefix" < "ok"
        + _f(b"ok")
        + _f(b"b:true")
    )
    micros = (WHEN - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)
    msg = (
        b"oos-audit-v1"
        + _f(b"u:" + str(PRINCIPAL).encode())
        + _f(b"7")
        + _f(str(micros).encode())
        + _f(b"user")
        + _f(str(PRINCIPAL).encode())
        + _f(b"profile.updated")
        + _f(b"profile")
        + _f(str(SUBJECT).encode())
        + _f(b"success")
        + _f(b"")
        + _f(details)
    )
    return hashlib.sha256(prev + msg).digest()


def _event(seq: int = 7, prev: bytes = bytes(32)) -> AuditEvent:
    return AuditEvent(
        scope=f"u:{PRINCIPAL}",
        seq=seq,
        occurred_at=WHEN,
        actor_type="user",
        actor_ref=PRINCIPAL,
        action="profile.updated",
        subject_type="profile",
        subject_id=SUBJECT,
        outcome="success",
        reason_code=None,
        details={"ok": True, "hash_prefix": "0a1b2c3d4e5f6071", "count": 3},
        prev_hash=prev,
        event_hash=b"",
    )


def test_hash_matches_an_independent_construction() -> None:
    prev = hashlib.sha256(b"previous").digest()
    ev = _event(prev=prev)
    assert event_hash(ev) == _independent_hash(prev)


def test_golden_vector_is_stable() -> None:
    # Pinned: changing the encoding breaks every stored chain (needs a new domain prefix).
    assert event_hash(_event()).hex() == _independent_hash(bytes(32)).hex()
    assert event_hash(_event()).hex() == GOLDEN_HEX


GOLDEN_HEX = "aed7f0c0548fccc45238c7d3f3bb6c43f95b4e6d93e8505b57863e2d63618d96"


def test_canonical_details_sorted_and_typed() -> None:
    assert canonical_details({}) == b""
    assert canonical_details({"b": 1, "a": "x"}) == _f(b"a") + _f(b"s:x") + _f(b"b") + _f(b"i:1")
    # bool is checked before int (True is an int in Python)
    assert canonical_details({"a": False}) == _f(b"a") + _f(b"b:false")


@pytest.mark.parametrize(
    "details",
    [
        {"count": 1.5},
        {"count": None},
        {"count": [1]},
        {"count": {"x": 1}},
        {"hash_prefix": "has space"},
        {"hash_prefix": "a@b.example"},
        {"hash_prefix": ""},
        {"hash_prefix": "x" * 129},
        {"Not_Allowed": "x"},
        {"unknown_key": "x"},
        {"count": 10**15},
    ],
)
def test_validate_details_rejects_free_text_and_unknown_keys(details: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="details"):
        chain.validate_details(details)


def test_validate_details_accepts_ids_counts_and_flags() -> None:
    ok = {"job_id": str(SUBJECT), "count": -3, "ok": True, "error_code": "EMAIL_SEND_FAILED"}
    assert chain.validate_details(ok) == ok


def _linked(n: int) -> list[AuditEvent]:
    events: list[AuditEvent] = []
    prev = chain.ZERO_HASH
    for seq in range(1, n + 1):
        ev = replace(_event(seq=seq, prev=prev))
        ev = replace(ev, event_hash=event_hash(ev))
        events.append(ev)
        prev = ev.event_hash
    return events


def test_verify_accepts_an_intact_chain() -> None:
    events = _linked(4)
    result = verify_events(events[0].scope, events, Head(4, events[-1].event_hash))
    assert result.ok
    assert result.checked == 4
    assert result.first_bad_seq is None


def test_verify_detects_a_tampered_middle_row() -> None:
    events = _linked(4)
    events[1] = replace(events[1], details={"count": 999})
    result = verify_events(events[0].scope, events, Head(4, events[-1].event_hash))
    assert not result.ok
    assert result.first_bad_seq == 2
    assert result.reason == "hash_mismatch"


def test_verify_detects_a_deleted_middle_row() -> None:
    events = _linked(4)
    del events[2]
    result = verify_events(events[0].scope, events, Head(4, events[-1].event_hash))
    assert not result.ok
    assert result.first_bad_seq == 4
    assert result.reason == "seq_gap"


def test_verify_detects_a_deleted_tail_through_the_head() -> None:
    events = _linked(4)
    head = Head(4, events[-1].event_hash)
    result = verify_events(events[0].scope, events[:3], head)
    assert not result.ok
    assert result.reason == "head_mismatch"


def test_verify_detects_a_relinked_chain() -> None:
    events = _linked(3)
    events[2] = replace(events[2], prev_hash=hashlib.sha256(b"x").digest())
    events[2] = replace(events[2], event_hash=event_hash(events[2]))
    result = verify_events(events[0].scope, events, Head(3, events[-1].event_hash))
    assert not result.ok
    assert result.first_bad_seq == 3
    assert result.reason == "prev_hash_mismatch"


def test_verify_requires_a_head_for_a_non_empty_chain() -> None:
    events = _linked(1)
    assert verify_events(events[0].scope, events, None).reason == "head_missing"
    assert verify_events("system", [], None).ok
