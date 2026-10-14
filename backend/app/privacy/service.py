"""Privacy use cases (P1-T21; API_SPEC EP-PRIV-03/04/05/06; FR-PRIV-1..3).

Export SLA and deletion SLA (immediate session revocation, purge after the 60-minute grace,
at most grace + 24 h while the deletion-status mail is pending) are PROVISIONAL pending the
owner's decision U-7; they are constants of the schema and the worker, not promises in copy.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from fastapi import Request

from app.audit.service import record as audit_record
from app.email.jobs import enqueue_email
from app.identity import repo as identity_repo
from app.identity.service import client_ip, enforce_limits
from app.identity.sessions import IdentityRuntime
from app.identity.tokens import new_token, parse_token
from app.jobs import service as jobs_service
from app.platform import userlimits
from app.platform.db import transaction
from app.platform.errors import AppError, NotFound
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction
from app.privacy import repo
from app.privacy.worker import DELETE_ACCOUNT
from app.profile import service as profile_service
from app.queue.service import enqueue

# Review L-4: every class U/C table has an export decision; tests fail for a new table until
# one is recorded here (tests/unit/privacy).
EXPORT_COVERAGE: Final = {
    "public.users": "export: account (email, created_at, email_verified_at, status)",
    "public.profiles": "export: profile.service.export_user_data (preferences)",
    "public.profile_skills": "export: profile.service.export_user_data",
    "public.profile_experiences": "export: profile.service.export_user_data",
    "public.profile_educations": "export: profile.service.export_user_data",
    "public.profile_projects": "export: profile.service.export_user_data",
    "public.profile_credentials": "export: profile.service.export_user_data",
    "public.profile_links": "export: profile.service.export_user_data",
    "public.job_user_states": "export: jobs.service.export_user_data (job_states)",
    "public.job_reports": "export: jobs.service.export_user_data (job_reports)",
    "public.policy_acceptances": "export: privacy.repo.acceptances",
    "public.match_results": "excluded: derived cache, recomputable (FR-PRIV-1)",
    "public.sessions": "excluded: security tokens (hashes), not user content",
    "public.one_time_tokens": "excluded: security tokens (hashes), not user content",
    "public.audit_principals": "excluded: pseudonymous audit mapping, no app-role access",
}

EXPORT: Final = userlimits.UserLimit("export", 3, 24 * 3600)  # R-EXPORT: 3 per user per day
EXPORT_FORMAT: Final = "opportunity-os-export"
EXPORT_VERSION: Final = 1
# Slack so the first purge attempt lands after the grace has passed in the database clock.
RUN_AT_SLACK: Final = timedelta(seconds=5)


def _user_limit(rt: IdentityRuntime, ctx: RequestContext, limit: userlimits.UserLimit) -> None:
    pepper = rt.settings.limiter_pepper.get_secret_value()
    userlimits.enforce(rt.factory, userlimits.user_key(pepper, limit, ctx.user_id), limit)


def require_same_origin(request: Request) -> None:
    """EP-PRIV-03: a GET, but ``Sec-Fetch-Site: same-origin`` is required, so a cross-site
    navigation or a script on another site cannot trigger the download (API_SPEC 2)."""
    if request.headers.get("sec-fetch-site", "").strip().lower() != "same-origin":
        raise AppError("CSRF_FAILED")


def export(rt: IdentityRuntime, ctx: RequestContext) -> Iterator[bytes]:
    """Collect every module's ``export_user_data`` in ONE scoped transaction (a consistent
    snapshot), audit it there, then stream the serialized document section by section. No
    hashes or tokens: modules export user content only; the match cache is excluded."""
    _user_limit(rt, ctx, EXPORT)
    scope = TenantScope.of(ctx)
    with scoped_transaction(rt.factory, scope) as session:
        account = repo.account(session, scope)
        if account is None:
            raise AppError("SESSION_EXPIRED")
        sections: list[tuple[str, Any]] = [
            ("format", EXPORT_FORMAT),
            ("version", EXPORT_VERSION),
            ("exported_at", datetime.now(UTC).isoformat()),
            ("account", account),
            ("profile", profile_service.export_user_data(session, scope)),
            *jobs_service.export_user_data(session, scope).items(),
            ("policy_acceptances", repo.acceptances(session, scope)),
        ]
        audit_record(session, "privacy.export", subject_type="user", subject_id=ctx.user_id)

    def chunks() -> Iterator[bytes]:
        yield b"{"
        for i, (key, value) in enumerate(sections):
            sep = "," if i else ""
            yield f"{sep}{json.dumps(key)}:{json.dumps(value, ensure_ascii=False)}".encode()
        yield b"}"

    return chunks()


def request_deletion(rt: IdentityRuntime, ctx: RequestContext) -> datetime:
    """EP-PRIV-04: one transaction: ``user_set_status`` (reauth proof; revokes every session,
    creates the queued request with the status-token hash, audits), the sealed
    ``deletion_status`` mail and the ``delete_account`` job (request id only, run_at after the
    grace). Returns the earliest purge time."""
    _user_limit(rt, ctx, userlimits.WRITE)
    raw_token, token_hash = new_token()
    scope = TenantScope.of(ctx)
    with scoped_transaction(rt.factory, scope) as session:
        me = identity_repo.get_me(session, scope)
        if me is None:
            raise AppError("SESSION_EXPIRED")
        grace = repo.grace_minutes(session)
        proof = rt.minter.mint("user_set_status", ctx, ("deletion_requested", token_hash.hex()))
        change = repo.user_set_status(session, "deletion_requested", token_hash, proof)
        if change.outcome == "denied":
            raise AppError("REAUTH_REQUIRED")
        if change.outcome != "ok" or change.request_id is None or change.requested_at is None:
            raise AppError("CONFLICT")
        request_id = str(change.request_id)
        enqueue_email(
            session,
            rt.settings.email_seal_public_key,
            template="deletion_status",
            user_id=ctx.user_id,
            email_normalized=me.email_normalized,
            token=raw_token,
            extra={"deletion_request_id": request_id},
        )
        run_at = change.requested_at + timedelta(minutes=grace) + RUN_AT_SLACK
        enqueue(
            session,
            DELETE_ACCOUNT,
            {"deletion_request_id": request_id},
            dedupe_key=f"{DELETE_ACCOUNT}:{request_id}",
            run_at=run_at,
        )
    return run_at


DELETION_STATUS_GLOBAL: Final = "priv_deletion_status_global"

_PUBLIC_STATUS: Final = {
    "queued": "queued",
    "purging": "purging",
    "failed": "purging",  # still in progress for the user; the SLA monitor alerts the owner
    "completed": "completed",
    "cancelled": "cancelled",
}


def deletion_status(rt: IdentityRuntime, request: Request, token: str) -> str:
    """EP-PRIV-05: token only in the POST body; unknown, malformed or expired is 404.

    Per-IP limit when the client IP is trusted; otherwise (RG5) one global per-minute ceiling,
    counted only for WELL-FORMED tokens (a malformed one is refused before any database work).
    """
    ip = client_ip(rt, request)
    if ip:
        enforce_limits(rt, [("priv_deletion_status_ip", "ip", ip)])
    token_hash = parse_token(token)
    if token_hash is None:
        raise NotFound()
    if not ip:
        enforce_limits(rt, [(DELETION_STATUS_GLOBAL, "global", "deletion_status")])
    with transaction(rt.factory) as session:
        status = repo.deletion_status_lookup(session, token_hash)
    if status is None or status not in _PUBLIC_STATUS:
        raise NotFound()
    return _PUBLIC_STATUS[status]


def acceptance_history(rt: IdentityRuntime, ctx: RequestContext) -> list[dict[str, Any]]:
    scope = TenantScope.of(ctx)
    with scoped_transaction(rt.factory, scope) as session:
        return repo.acceptances(session, scope)
