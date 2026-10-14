"""Rate limiting through the increment-only definer ``rate_limit_hit`` (P1-T10 acceptance 3;
DATABASE_SCHEMA 3.5, API_SPEC 1.7, D9, SEC-DB-18, SEC-DB-25, SEC-RL-05..07).

Keys are HMAC-SHA256 under the S4 limiter pepper (raw emails/IPs are never stored). The window
start is computed by the database clock inside the same statement, so ``rate_limit_hit``'s
"current window only" rule never races the API clock. The client IP is trusted ONLY when the
edge's shared-secret header ``X-Edge-Auth`` verifies (constant-time); otherwise per-IP limits
are OFF and only per-email limits apply (``ip_limits=false`` in ``/meta/features``). IPv6
addresses aggregate to their /64.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.platform.errors import RateLimited

SCOPES: Final = frozenset(
    {
        "auth_login_email",
        "auth_login_ip",
        "auth_register_email",
        "auth_register_ip",
        "auth_resend_email",
        "auth_resend_ip",
        "auth_forgot_email",
        "auth_forgot_ip",
        "auth_verify_reset_ip",
        "auth_verify_reset_global",
        "auth_login_global",
        "priv_deletion_status_ip",
        "priv_deletion_status_global",
        "read",
        "write",
        "search",
        "export",
        "admin",
    }
)


@dataclass(frozen=True)
class Limit:
    scope: str
    max_hits: int
    window_s: int


LIMITS: Final = {
    "auth_login_email": Limit("auth_login_email", 5, 15 * 60),  # failures
    "auth_login_ip": Limit("auth_login_ip", 20, 15 * 60),
    "auth_register_email": Limit("auth_register_email", 3, 3600),
    "auth_register_ip": Limit("auth_register_ip", 5, 3600),
    "auth_resend_email": Limit("auth_resend_email", 3, 3600),
    "auth_resend_ip": Limit("auth_resend_ip", 5, 3600),
    "auth_forgot_email": Limit("auth_forgot_email", 3, 3600),
    "auth_forgot_ip": Limit("auth_forgot_ip", 5, 3600),
    "auth_verify_reset_ip": Limit("auth_verify_reset_ip", 10, 3600),
    # Counts only WELL-FORMED but invalid tokens (RG2 M2); malformed ones are refused uncounted.
    "auth_verify_reset_global": Limit("auth_verify_reset_global", 600, 60),
    # Combined login/register/forgot/resend ceiling applied when per-IP limits are OFF (RG2 M3).
    "auth_login_global": Limit("auth_login_global", 300, 60),
    # EP-PRIV-05 (P1-T21): only when per-IP limits are on; else the 256-bit token suffices.
    "priv_deletion_status_ip": Limit("priv_deletion_status_ip", 10, 3600),
    # EP-PRIV-05 when per-IP limits are OFF (RG5; scope added by migration 0009): one ceiling
    # for every caller bounds the database work of well-formed lookups. The status page is
    # opened rarely (a link in one email per deletion), so 60 per minute is ample.
    "priv_deletion_status_global": Limit("priv_deletion_status_global", 60, 60),
}

_HIT = text(
    "SELECT public.rate_limit_hit(:scope, :key, "
    "pg_catalog.to_timestamp(pg_catalog.floor(EXTRACT(EPOCH FROM pg_catalog.clock_timestamp()) "
    "/ :w) * :w), pg_catalog.make_interval(secs => :w))"
)
_EPOCH_NOW = text("SELECT EXTRACT(EPOCH FROM pg_catalog.clock_timestamp())")


def limiter_key(pepper: str, kind: str, value: str) -> bytes:
    return hmac.new(pepper.encode(), f"{kind}:{value}".encode(), hashlib.sha256).digest()


def aggregate_ip(raw: str) -> str | None:
    """IPv4 as-is; IPv6 aggregated to its /64; None when not an IP."""
    try:
        addr = ipaddress.ip_address(raw.strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


def edge_verified(headers: dict[str, str], trusted_secret: str) -> bool:
    """True only when the edge's shared-secret header matches (constant-time)."""
    if not trusted_secret:
        return False
    presented = headers.get("x-edge-auth", "")
    return hmac.compare_digest(presented.encode(), trusted_secret.encode())


def trusted_client_ip(headers: dict[str, str], trusted_secret: str) -> str | None:
    """Client IP from X-Forwarded-For ONLY when X-Edge-Auth verifies (API_SPEC 1.7).

    The RIGHT-MOST entry is used: it is the one the trusted hop appended; everything to its
    left came from the client and can be spoofed (RG2 M4).
    """
    if not edge_verified(headers, trusted_secret):
        return None
    forwarded = headers.get("x-forwarded-for", "")
    last = forwarded.split(",")[-1].strip() if forwarded else ""
    return aggregate_ip(last) if last else None


class Limiter:
    def __init__(self, pepper: str) -> None:
        self._pepper = pepper

    def key(self, kind: str, value: str) -> bytes:
        return limiter_key(self._pepper, kind, value)

    def hit(self, session: Session, scope: str, key: bytes) -> None:
        """Count one hit; raise 429 with Retry-After when over the limit."""
        if scope not in SCOPES:
            raise ValueError("unknown rate-limit scope")
        limit = LIMITS[scope]
        count = session.execute(
            _HIT, {"scope": scope, "key": key, "w": limit.window_s}
        ).scalar_one()
        if int(count) > limit.max_hits:
            now = float(session.execute(_EPOCH_NOW).scalar_one())
            retry = max(1, math.ceil(limit.window_s - (now % limit.window_s)))
            raise RateLimited(headers={"Retry-After": str(retry)})
