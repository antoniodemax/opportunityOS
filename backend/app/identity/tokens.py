"""Opaque tokens (P1-T09/T10; DATABASE_SCHEMA 3.2, 3.3, 3.7).

32 random bytes, URL-safe base64 without padding for transport; only SHA-256 is stored. Invite
codes (128-bit) are stored as HMAC-SHA256 under the S4 pepper (3.7).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
from typing import Final

TOKEN_BYTES: Final = 32
_TOKEN_RE: Final = re.compile(r"[A-Za-z0-9_-]{43}")
_INVITE_RE: Final = re.compile(r"[A-Za-z0-9_-]{22}")


def new_token() -> tuple[str, bytes]:
    """(raw URL-safe token, sha256 digest)."""
    raw = base64.urlsafe_b64encode(secrets.token_bytes(TOKEN_BYTES)).rstrip(b"=").decode()
    return raw, sha256(raw)


def sha256(raw: str) -> bytes:
    return hashlib.sha256(raw.encode("ascii")).digest()


def parse_token(raw: str) -> bytes | None:
    """Digest of a well-formed token, None for anything else (no DB call for garbage)."""
    if not isinstance(raw, str) or not _TOKEN_RE.fullmatch(raw):
        return None
    try:
        base64.urlsafe_b64decode(raw + "=")
    except (binascii.Error, ValueError):
        return None
    return sha256(raw)


def new_invite_code() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b"=").decode()


def invite_hash(code: str, pepper: str) -> bytes:
    """HMAC-SHA256(pepper, code). Malformed codes still hash (equal work, never match)."""
    normalized = code.strip() if isinstance(code, str) else ""
    if not _INVITE_RE.fullmatch(normalized):
        normalized = "!" + normalized[:64]
    return hmac.new(pepper.encode(), b"invite:" + normalized.encode(), hashlib.sha256).digest()


def normalize_email(email: str) -> str:
    return email.strip().lower()
