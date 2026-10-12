"""Sealed email secrets (P1-T09 acceptance 5; DATABASE_SCHEMA 6.1, N-1, SEC-DB-17, SEC-DB-26).

The API seals ``{v, job_id, template, user_id, recipient_email_normalized, token, issued_at}``
with a libsodium sealed box (PyNaCl ``SealedBox``, X25519 + XSalsa20-Poly1305) to the worker's
public key ``EMAIL_SEAL_PUBLIC_KEY``. Only the worker holds ``EMAIL_SEAL_PRIVATE_KEY`` (the API
refuses to start with it), so no app-role SQL session and not the API itself can open a row's
``sealed_secret``. The worker checks the binding (job id, template, user id) and the age before
it uses the token. Keys are 32 raw bytes, standard base64 in the environment.
DECISIONS D-014: implemented pending owner acceptance.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, PublicKey, SealedBox

VERSION: Final = 1
TEMPLATES: Final = frozenset(
    {"verify_email", "reset_password", "account_exists_notice", "deletion_status"}
)
MAX_AGE: Final = {"reset_password": timedelta(hours=1)}
DEFAULT_MAX_AGE: Final = timedelta(hours=24)
CREATED_SKEW: Final = timedelta(minutes=5)


class SealError(Exception):
    """A sealed secret cannot be opened or does not match its job (stable, data-free)."""


def _b64(value: str) -> bytes:
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("invalid key encoding") from None
    if len(raw) != 32:
        raise ValueError("invalid key length")
    return raw


def parse_public_key(value: str) -> PublicKey:
    return PublicKey(_b64(value))


def parse_private_key(value: str) -> PrivateKey:
    return PrivateKey(_b64(value))


def generate_keypair() -> tuple[str, str]:
    """(public, private) base64. Owner CLI ``seal-keygen`` and local ephemeral fallback."""
    key = PrivateKey.generate()
    return (
        base64.b64encode(bytes(key.public_key)).decode(),
        base64.b64encode(bytes(key)).decode(),
    )


@dataclass(frozen=True)
class SealedEmail:
    job_id: uuid.UUID
    template: str
    user_id: uuid.UUID | None
    recipient_email_normalized: str
    token: str | None
    issued_at: datetime

    def __repr__(self) -> str:
        return f"SealedEmail(template={self.template!r}, <redacted>)"


def seal(public_key: str, message: SealedEmail) -> bytes:
    if message.template not in TEMPLATES:
        raise ValueError("unknown template")
    body: dict[str, Any] = {
        "v": VERSION,
        "job_id": str(message.job_id),
        "template": message.template,
        "user_id": None if message.user_id is None else str(message.user_id),
        "recipient_email_normalized": message.recipient_email_normalized,
        "token": message.token,
        "issued_at": int(message.issued_at.timestamp()),
    }
    plaintext = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    return bytes(SealedBox(parse_public_key(public_key)).encrypt(plaintext))


def open_sealed(
    private_key: str,
    ciphertext: bytes | None,
    *,
    job_id: uuid.UUID,
    template: str,
    user_id: uuid.UUID | None,
    created_at: datetime,
    now: datetime | None = None,
) -> SealedEmail:
    """Open and check the binding (job id, template, user id) and age (SEC-DB-26)."""
    if not ciphertext:
        raise SealError("missing")
    try:
        plaintext = SealedBox(parse_private_key(private_key)).decrypt(ciphertext)
        body = json.loads(plaintext)
    except (CryptoError, ValueError, TypeError):
        raise SealError("unopenable") from None
    try:
        if body["v"] != VERSION:
            raise SealError("version")
        sealed_job = uuid.UUID(body["job_id"])
        sealed_user = None if body["user_id"] is None else uuid.UUID(body["user_id"])
        issued_at = datetime.fromtimestamp(int(body["issued_at"]), tz=UTC)
        message = SealedEmail(
            job_id=sealed_job,
            template=str(body["template"]),
            user_id=sealed_user,
            recipient_email_normalized=str(body["recipient_email_normalized"]),
            token=None if body["token"] is None else str(body["token"]),
            issued_at=issued_at,
        )
    except (KeyError, ValueError, TypeError):
        raise SealError("malformed") from None
    if message.job_id != job_id or message.template != template:
        raise SealError("binding")
    if message.user_id != user_id:  # both None or equal (SEC-DB-26)
        raise SealError("binding")
    current = now or datetime.now(UTC)
    max_age = MAX_AGE.get(template, DEFAULT_MAX_AGE)
    if not (current - max_age <= message.issued_at <= current + CREATED_SKEW):
        raise SealError("age")
    if abs(message.issued_at - created_at) > CREATED_SKEW:
        raise SealError("age")
    return message
