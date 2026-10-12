"""Audit module: hash-chained, append-only events (DATABASE_SCHEMA 6.2; ADR 0006 item 7)."""

from __future__ import annotations

from app.audit.chain import VerifyResult, verify_chain
from app.audit.service import record

__all__ = ["VerifyResult", "record", "verify_chain"]
