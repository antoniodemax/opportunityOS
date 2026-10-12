"""Signed opaque keyset cursors for EP-JOB-01 (API_SPEC 1.6).

``<payload>.<mac>``, both base64url without padding (matches the SPA's
``^[A-Za-z0-9._~-]*$``). The payload binds the sort mode and a digest of the filters, so a
cursor replayed with another sort or filter set, or any tampered byte, is ``400 BAD_REQUEST``.
The key is derived from ``CSRF_HMAC_SECRET`` with a fixed label (domain separation), so no new
secret is needed and a cursor can never be confused with a CSRF token.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from app.platform.errors import BadRequest

_LABEL = b"oos/jobs-cursor/v1"
MAX_CURSOR_CHARS = 1024


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def derive_key(secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), _LABEL, hashlib.sha256).digest()


def filters_digest(filters: Any) -> str:
    raw = json.dumps(filters, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def encode(key: bytes, mode: str, digest: str, position: list[Any]) -> str:
    payload = json.dumps(
        {"m": mode, "f": digest, "p": position}, separators=(",", ":"), default=str
    ).encode("utf-8")
    mac = hmac.new(key, payload, hashlib.sha256).digest()[:16]
    return f"{_b64(payload)}.{_b64(mac)}"


def decode(key: bytes, cursor: str, mode: str, digest: str) -> list[Any]:
    try:
        if len(cursor) > MAX_CURSOR_CHARS:
            raise ValueError("too long")
        payload_b64, mac_b64 = cursor.split(".")
        payload, mac = _unb64(payload_b64), _unb64(mac_b64)
        expected = hmac.new(key, payload, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(mac, expected):
            raise ValueError("bad mac")
        body = json.loads(payload)
        if body.get("m") != mode or body.get("f") != digest or not isinstance(body.get("p"), list):
            raise ValueError("mismatch")
        position: list[Any] = body["p"]
        return position
    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
        raise BadRequest() from exc
