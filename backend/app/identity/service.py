"""Identity use cases (P1-T09, P1-T10). Thin routes call these; all writes go through definers.

Equal work (SEC-AUTH-10): every registration branch hashes the password with the same Argon2
parameters; login verifies against a dummy hash for unknown users. Argon2 runs outside any
database transaction (the semaphore can make it wait; a pooled connection must not be held).
Rate-limit hits commit in their own transaction BEFORE the guarded work, so a 429 cannot roll
its own count back.

Limiter decisions (RG2, API_SPEC 1.7):
- login counts ATTEMPTS per submitted normalized email BEFORE Argon2 (bounds CPU; the
  increment-only definer has no read path, so a non-counting pre-check is impossible);
- reauth counts FAILURES only, on the shared login key; when that key is over its limit the
  failing session is revoked and 429 returned, so a stolen session cannot keep guessing;
- verify/reset: a malformed token is refused with 400 before any limiter and is not counted;
  the global ``auth_verify_reset_global`` ceiling counts only well-formed but invalid tokens;
- when per-IP limits are off (no verified edge header) login/register/forgot/resend share the
  global ``auth_login_global`` ceiling.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import Request

from app.audit.service import record as audit_record
from app.email.jobs import enqueue_email
from app.identity import repo
from app.identity.passwords import password_problem
from app.identity.sessions import IdentityRuntime, set_principal_gucs
from app.identity.tokens import invite_hash, new_token, normalize_email, parse_token
from app.platform import context as request_context
from app.platform.ctxproof import PresessionBinding
from app.platform.db import transaction
from app.platform.errors import (
    AppError,
    BadRequest,
    ErrorDetail,
    NotFound,
    RateLimited,
    ServiceUnavailable,
    ValidationFailed,
)
from app.platform.logging import log_event, ua_family
from app.platform.ratelimit import trusted_client_ip
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction

logger = logging.getLogger("app.identity")

ACCEPTED = {"status": "check_your_email"}


def _denied(op: str) -> AppError:
    # A proof the database refuses means misconfiguration (key mismatch) or tampering; it is
    # independent of any account, so it reveals nothing to the caller.
    log_event(logger, logging.ERROR, "identity.ctx_denied", error_code="CTX_INVALID", route=op)
    return ServiceUnavailable()


def client_ip(rt: IdentityRuntime, request: Request) -> str | None:
    headers = {k.lower(): v for k, v in request.headers.items()}
    return trusted_client_ip(headers, rt.settings.trusted_proxy_secret.get_secret_value())


def enforce_limits(rt: IdentityRuntime, hits: Iterable[tuple[str, str, str]]) -> None:
    """``(scope, key_kind, value)`` hits in one committed transaction, then 429 if any is over."""
    over: RateLimited | None = None
    with transaction(rt.factory) as session:
        for scope, kind, value in hits:
            try:
                rt.limiter.hit(session, scope, rt.limiter.key(kind, value))
            except RateLimited as exc:
                over = over or exc
    if over is not None:
        raise over


def _ip_hits(rt: IdentityRuntime, request: Request, scope: str) -> list[tuple[str, str, str]]:
    """Per-IP hit when the client IP is trusted; otherwise the global auth ceiling (RG2 M3)."""
    ip = client_ip(rt, request)
    if ip:
        return [(scope, "ip", ip)]
    if scope in _GLOBAL_WHEN_NO_IP:
        return [("auth_login_global", "global", "auth")]
    return []


_GLOBAL_WHEN_NO_IP = frozenset(
    {"auth_login_ip", "auth_register_ip", "auth_forgot_ip", "auth_resend_ip"}
)


def _invalid_token(rt: IdentityRuntime) -> AppError:
    """A well-formed token that matched nothing: counted on the global ceiling (RG2 M2)."""
    try:
        enforce_limits(rt, [("auth_verify_reset_global", "global", "verify_reset")])
    except RateLimited as exc:
        return exc
    return BadRequest()


def _check_password(password: str, field: str = "password") -> None:
    problem = password_problem(password)
    if problem is not None:
        raise ValidationFailed(
            details=[ErrorDetail(field=field, code=problem, message="Invalid value.")]
        )


# --- Registration and verification (P1-T09) ------------------------------------------------------


def register(
    rt: IdentityRuntime,
    request: Request,
    *,
    email: str,
    password: str,
    terms_version: str,
    privacy_version: str,
    invite_code: str | None,
) -> dict[str, str]:
    _check_password(password)
    norm = normalize_email(email)
    with transaction(rt.factory) as session:
        current = repo.current_policies(session)
    terms, privacy = current.get("terms"), current.get("privacy")
    if terms is None or privacy is None:
        raise ServiceUnavailable()
    if terms.version != terms_version or privacy.version != privacy_version:
        raise ValidationFailed(
            details=[
                ErrorDetail(field="terms_version", code="not_current", message="Invalid value.")
            ]
        )
    enforce_limits(
        rt,
        [("auth_register_email", "email", norm), *_ip_hits(rt, request, "auth_register_ip")],
    )
    password_hash = rt.hasher.hash(password)  # every branch: identical Argon2 work
    raw_token, token_hash = new_token()
    user_id = uuid.uuid4()
    code_hash = invite_hash(invite_code or "", rt.settings.limiter_pepper.get_secret_value())
    with transaction(rt.factory) as session:
        proof = rt.minter.mint("user_register", PresessionBinding(), (norm, token_hash.hex()))
        outcome = repo.user_register(
            session,
            user_id=user_id,
            email=email.strip(),
            email_normalized=norm,
            password_hash=password_hash,
            invite_code_hash=code_hash,
            terms_document_id=terms.id,
            privacy_document_id=privacy.id,
            verify_token_hash=token_hash,
            proof=proof,
        )
        if outcome == "denied":
            raise _denied("user_register")
        public_key = rt.settings.email_seal_public_key
        if outcome == "created":
            enqueue_email(
                session,
                public_key,
                template="verify_email",
                user_id=user_id,
                email_normalized=norm,
                token=raw_token,
            )
        elif outcome == "exists":
            enqueue_email(
                session,
                public_key,
                template="account_exists_notice",
                user_id=None,
                email_normalized=norm,
                token=None,
            )
        elif outcome == "invite_rejected":
            repo.record_auth_failure(
                session,
                "invite_rejected",
                rt.limiter.key("email", norm),
                request_context.get_request_id(),
            )
    return ACCEPTED


def verify_email(rt: IdentityRuntime, request: Request, token: str) -> None:
    token_hash = parse_token(token)
    if token_hash is None:
        raise BadRequest()  # malformed: refused before any limiter, not counted (RG2 M2)
    enforce_limits(rt, _ip_hits(rt, request, "auth_verify_reset_ip"))
    with transaction(rt.factory) as session:
        proof = rt.minter.mint("email_verify_complete", PresessionBinding(), (token_hash.hex(),))
        outcome = repo.email_verify_complete(session, token_hash, proof)
    if outcome == "denied":
        raise _denied("email_verify_complete")
    if outcome != "ok":
        raise _invalid_token(rt)


def _issue_token(rt: IdentityRuntime, purpose: str, template: str, norm: str) -> None:
    raw_token, token_hash = new_token()
    with transaction(rt.factory) as session:
        proof = rt.minter.mint(
            "token_issue", PresessionBinding(), (purpose, norm, token_hash.hex())
        )
        repo.token_issue(session, purpose, norm, token_hash, proof)
        # Enqueued for known and unknown emails alike; the worker resolves the recipient and
        # drops ineligible ones (6.1), so the response and the work never reveal existence.
        enqueue_email(
            session,
            rt.settings.email_seal_public_key,
            template=template,
            user_id=None,
            email_normalized=norm,
            token=raw_token,
        )


def resend_verification(rt: IdentityRuntime, request: Request, email: str) -> dict[str, str]:
    norm = normalize_email(email)
    enforce_limits(
        rt, [("auth_resend_email", "email", norm), *_ip_hits(rt, request, "auth_resend_ip")]
    )
    _issue_token(rt, "verify_email", "verify_email", norm)
    return ACCEPTED


def forgot_password(rt: IdentityRuntime, request: Request, email: str) -> dict[str, str]:
    norm = normalize_email(email)
    enforce_limits(
        rt, [("auth_forgot_email", "email", norm), *_ip_hits(rt, request, "auth_forgot_ip")]
    )
    _issue_token(rt, "reset_password", "reset_password", norm)
    return ACCEPTED


def reset_password(rt: IdentityRuntime, request: Request, token: str, new_password: str) -> None:
    token_hash = parse_token(token)
    if token_hash is None:
        raise BadRequest()  # malformed: refused before any limiter, not counted (RG2 M2)
    _check_password(new_password, "new_password")
    enforce_limits(rt, _ip_hits(rt, request, "auth_verify_reset_ip"))
    with transaction(rt.factory) as session:
        valid = repo.token_verify(session, "reset_password", token_hash)
    if not valid:  # no Argon2 work for a token that cannot succeed
        raise _invalid_token(rt)
    new_hash = rt.hasher.hash(new_password)
    with transaction(rt.factory) as session:
        proof = rt.minter.mint("password_reset_complete", PresessionBinding(), (token_hash.hex(),))
        outcome = repo.password_reset_complete(session, token_hash, new_hash, proof)
    if outcome == "denied":
        raise _denied("password_reset_complete")
    if outcome != "ok":
        raise _invalid_token(rt)


# --- Login, logout, session, reauth (P1-T10) ------------------------------------------------------


@dataclass(frozen=True)
class LoginResult:
    token: str
    ctx: RequestContext
    me: repo.Me


def _lookup(rt: IdentityRuntime, norm: str) -> repo.AuthUser | None:
    with transaction(rt.factory) as session:
        proof = rt.minter.mint("auth_lookup_user", PresessionBinding(), (norm,))
        return repo.auth_lookup_user(session, norm, proof)


def _fail(rt: IdentityRuntime, event: str, norm: str) -> AppError:
    with transaction(rt.factory) as session:
        repo.record_auth_failure(
            session, event, rt.limiter.key("email", norm), request_context.get_request_id()
        )
    return AppError("INVALID_CREDENTIALS")


def _revoke_presented(rt: IdentityRuntime, presented: str | None) -> None:
    """RG2 L7: a session cookie presented at login is revoked (no session fixation/stacking)."""
    token_hash = parse_token(presented) if presented else None
    if token_hash is None:
        return
    with transaction(rt.factory) as session:
        row = repo.session_lookup(session, token_hash)
        if row is None:
            return
        old = RequestContext(
            user_id=row.user_id,
            role=row.role,
            session_id=row.session_id,
            email_verified=row.email_verified,
            reauth_at=row.reauth_at,
        )
        set_principal_gucs(session, old)
        repo.session_revoke(
            session, old.session_id, rt.minter.mint("session_revoke", old, (str(old.session_id),))
        )


def login(
    rt: IdentityRuntime,
    request: Request,
    email: str,
    password: str,
    presented_token: str | None = None,
) -> LoginResult:
    norm = normalize_email(email)
    enforce_limits(
        rt, [("auth_login_email", "email", norm), *_ip_hits(rt, request, "auth_login_ip")]
    )
    user = _lookup(rt, norm)
    ok = rt.hasher.verify(password, None if user is None else user.password_hash)
    if user is None or not ok or user.status != "active":
        raise _fail(rt, "login_failed", norm)
    _revoke_presented(rt, presented_token)
    raw_token, token_hash = new_token()
    session_id = uuid.uuid4()
    ctx = RequestContext(
        user_id=user.user_id,
        role=user.role,
        session_id=session_id,
        email_verified=user.email_verified,
        reauth_at=None,
    )
    with transaction(rt.factory) as session:
        proof = rt.minter.mint(
            "session_create",
            PresessionBinding(user_id=user.user_id, session_id=session_id),
            (token_hash.hex(),),
        )
        outcome = repo.session_create(
            session,
            session_id=session_id,
            user_id=user.user_id,
            token_hash=token_hash,
            user_agent_summary=ua_family(request.headers.get("user-agent")),
            proof=proof,
        )
        if outcome != "created":
            raise _denied("session_create")
        set_principal_gucs(session, ctx)
        audit_record(session, "auth.login_succeeded", subject_type="session", subject_id=session_id)
        scope = TenantScope.of(ctx)
        me = repo.get_me(session, scope)
        required = repo.policy_acceptance_required(session, scope)
    if me is None:
        raise ServiceUnavailable()
    return LoginResult(raw_token, replace(ctx, policy_acceptance_required=required), me)


def logout(rt: IdentityRuntime, ctx: RequestContext) -> None:
    with scoped_transaction(rt.factory, TenantScope.of(ctx)) as session:
        proof = rt.minter.mint("session_revoke", ctx, (str(ctx.session_id),))
        outcome = repo.session_revoke(session, ctx.session_id, proof)
    if outcome == "denied":
        raise _denied("session_revoke")


def me(rt: IdentityRuntime, ctx: RequestContext) -> repo.Me:
    with scoped_transaction(rt.factory, TenantScope.of(ctx)) as session:
        found = repo.get_me(session, TenantScope.of(ctx))
    if found is None:
        raise AppError("SESSION_EXPIRED")
    return found


def reauth(
    rt: IdentityRuntime, request: Request, ctx: RequestContext, password: str
) -> RequestContext:
    own = me(rt, ctx)
    norm = own.email_normalized
    user = _lookup(rt, norm)
    ok = rt.hasher.verify(password, None if user is None else user.password_hash)
    if user is None or not ok or user.user_id != ctx.user_id:
        failure = _fail(rt, "reauth_failed", norm)
        # Failures only, on the shared login key (D9, RG2 M1). Over the limit, the session that
        # is guessing is revoked, so further guesses need a fresh (attempt-counted) login.
        try:
            enforce_limits(rt, [("auth_login_email", "email", norm)])
        except RateLimited:
            logout(rt, ctx)
            raise
        raise failure
    with scoped_transaction(rt.factory, TenantScope.of(ctx)) as session:
        reauth_at = repo.session_set_reauth(session, rt.minter.mint("session_set_reauth", ctx))
        if reauth_at is None:
            raise _denied("session_set_reauth")
        audit_record(
            session, "auth.reauth_succeeded", subject_type="session", subject_id=ctx.session_id
        )
    # The only permitted in-request change of the principal (2.5, N-2).
    return replace(ctx, reauth_at=reauth_at)


def change_password(rt: IdentityRuntime, ctx: RequestContext, new_password: str) -> str:
    _check_password(new_password, "new_password")
    new_hash = rt.hasher.hash(new_password)
    raw_token, token_hash = new_token()
    new_session = uuid.uuid4()
    with scoped_transaction(rt.factory, TenantScope.of(ctx)) as session:
        proof = rt.minter.mint("password_change", ctx, (str(new_session), token_hash.hex()))
        outcome = repo.password_change(session, new_hash, new_session, token_hash, proof)
    if outcome == "denied":
        raise AppError("REAUTH_REQUIRED")
    return raw_token


def accept_policies(
    rt: IdentityRuntime, ctx: RequestContext, terms_version: str, privacy_version: str
) -> None:
    scope = TenantScope.of(ctx)
    with scoped_transaction(rt.factory, scope) as session:
        current = repo.current_policies(session)
        terms, privacy = current.get("terms"), current.get("privacy")
        if (
            terms is None
            or privacy is None
            or terms.version != terms_version
            or privacy.version != privacy_version
        ):
            raise ValidationFailed(
                details=[
                    ErrorDetail(field="terms_version", code="not_current", message="Invalid value.")
                ]
            )
        repo.accept_policies(session, scope, [terms.id, privacy.id])


def current_policies(rt: IdentityRuntime) -> dict[str, repo.PolicyDoc]:
    with transaction(rt.factory) as session:
        return repo.current_policies(session)


POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
POLICY_KINDS = frozenset({"terms", "privacy"})
POLICY_VERSION_RE = re.compile(r"^[0-9A-Za-z.-]{1,32}$")
DRAFT_MARKER = "DRAFT, not legal advice"
MAX_POLICY_BYTES = 200_000


def policy_page_url(kind: str, version: str) -> str:
    """The SPA route that renders the document (API_SPEC EP-PRIV-01 "URLs of the rendered
    pages"). App-relative, so the SPA opens it in-app; the text comes from EP-PRIV-08."""
    return f"/policies/{kind}/{version}"


@dataclass(frozen=True)
class PolicyText:
    doc: repo.PolicyDoc
    text: str
    draft: bool


def policy_text(rt: IdentityRuntime, kind: str, version: str) -> PolicyText:
    """The exact bytes whose SHA-256 the database row records (seeded from ``data/policies``
    by migration 0003). Unknown kind/version, a missing file or a hash mismatch is 404: the
    API never serves text other than the version a user accepts."""
    if kind not in POLICY_KINDS or POLICY_VERSION_RE.fullmatch(version) is None:
        raise NotFound()
    with transaction(rt.factory) as session:
        doc = repo.policy_document(session, kind, version)
    if doc is None:
        raise NotFound()
    path = POLICY_DIR / f"{kind}-v{version}.md"
    try:
        raw = path.read_bytes()
    except OSError:
        log_event(logger, logging.ERROR, "policy.text_missing", error_code=kind)
        raise NotFound() from None
    if len(raw) > MAX_POLICY_BYTES or hashlib.sha256(raw).digest() != doc.content_sha256:
        log_event(logger, logging.ERROR, "policy.text_hash_mismatch", error_code=kind)
        raise NotFound()
    text = raw.decode("utf-8")
    return PolicyText(doc, text, DRAFT_MARKER in text)
