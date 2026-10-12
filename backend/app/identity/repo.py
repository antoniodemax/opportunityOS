"""Identity SQL (P1-T09/T10). Writes go ONLY through the identity definers (DATABASE_SCHEMA 3.6).

Every proof is minted by the caller from the in-memory principal immediately before the call
and sent as bound parameters (``ctxproof.SQL_ARG``). Functions that read user-owned rows
directly take ``scope: TenantScope`` (repository scope lint) and filter by it; RLS is the
backstop (the session dependency sets the GUCs from the same principal).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import TextClause, bindparam, text
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.orm import Session

from app.platform.ctxproof import SQL_ARG, CtxProof
from app.platform.tenancy import TenantScope


def _call(sql: str) -> TextClause:
    return text(sql).bindparams(bindparam("ctx_mac", type_=BYTEA))


@dataclass(frozen=True)
class SessionRow:
    session_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    status: str
    email_verified: bool
    reauth_at: datetime | None


_SESSION_LOOKUP = text(
    "SELECT o_session_id, o_user_id, o_role, o_status, o_email_verified, o_reauth_at "
    "FROM public.session_lookup(:h)"
).bindparams(bindparam("h", type_=BYTEA))


def session_lookup(session: Session, token_hash: bytes) -> SessionRow | None:
    row = session.execute(_SESSION_LOOKUP, {"h": token_hash}).first()
    if row is None:
        return None
    return SessionRow(
        session_id=row[0],
        user_id=row[1],
        role=row[2],
        status=row[3],
        email_verified=bool(row[4]),
        reauth_at=row[5],
    )


def session_touch(session: Session, proof: CtxProof) -> str:
    return str(
        session.execute(
            _call(f"SELECT public.session_touch({SQL_ARG})"), proof.params()
        ).scalar_one()
    )


def session_set_reauth(session: Session, proof: CtxProof) -> datetime | None:
    value = session.execute(
        _call(f"SELECT public.session_set_reauth({SQL_ARG})"), proof.params()
    ).scalar_one()
    return value if isinstance(value, datetime) else None


def session_revoke(session: Session, target: uuid.UUID, proof: CtxProof) -> str:
    return str(
        session.execute(
            _call(f"SELECT public.session_revoke(:sid, {SQL_ARG})"),
            {"sid": target, **proof.params()},
        ).scalar_one()
    )


def session_revoke_all(session: Session, keep_current: bool, proof: CtxProof) -> str:
    return str(
        session.execute(
            _call(f"SELECT public.session_revoke_all(:keep, {SQL_ARG})"),
            {"keep": keep_current, **proof.params()},
        ).scalar_one()
    )


@dataclass(frozen=True)
class AuthUser:
    user_id: uuid.UUID
    password_hash: str
    status: str
    role: str
    email_verified: bool

    def __repr__(self) -> str:
        return "AuthUser(<redacted>)"


def auth_lookup_user(session: Session, email_normalized: str, proof: CtxProof) -> AuthUser | None:
    row = session.execute(
        _call(
            "SELECT o_user_id, o_password_hash, o_status, o_role, o_email_verified_at "  # noqa: S608
            f"FROM public.auth_lookup_user(:email, {SQL_ARG})"
        ),
        {"email": email_normalized, **proof.params()},
    ).first()
    if row is None:
        return None
    return AuthUser(row[0], row[1], row[2], row[3], row[4] is not None)


def user_register(
    session: Session,
    *,
    user_id: uuid.UUID,
    email: str,
    email_normalized: str,
    password_hash: str,
    invite_code_hash: bytes,
    terms_document_id: uuid.UUID,
    privacy_document_id: uuid.UUID,
    verify_token_hash: bytes,
    proof: CtxProof,
) -> str:
    stmt = text(
        "SELECT public.user_register(:uid, :email, :norm, :pw, :invite, :terms, :privacy, :tok, "
        f"{SQL_ARG})"
    ).bindparams(
        bindparam("ctx_mac", type_=BYTEA),
        bindparam("invite", type_=BYTEA),
        bindparam("tok", type_=BYTEA),
    )
    return str(
        session.execute(
            stmt,
            {
                "uid": user_id,
                "email": email,
                "norm": email_normalized,
                "pw": password_hash,
                "invite": invite_code_hash,
                "terms": terms_document_id,
                "privacy": privacy_document_id,
                "tok": verify_token_hash,
                **proof.params(),
            },
        ).scalar_one()
    )


def session_create(
    session: Session,
    *,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    token_hash: bytes,
    user_agent_summary: str | None,
    proof: CtxProof,
) -> str:
    stmt = text(f"SELECT public.session_create(:sid, :uid, :tok, :ua, {SQL_ARG})").bindparams(
        bindparam("ctx_mac", type_=BYTEA), bindparam("tok", type_=BYTEA)
    )
    return str(
        session.execute(
            stmt,
            {
                "sid": session_id,
                "uid": user_id,
                "tok": token_hash,
                "ua": user_agent_summary,
                **proof.params(),
            },
        ).scalar_one()
    )


def token_issue(
    session: Session, purpose: str, email_normalized: str, token_hash: bytes, proof: CtxProof
) -> None:
    stmt = text(f"SELECT public.token_issue(:p, :email, :tok, {SQL_ARG})").bindparams(
        bindparam("ctx_mac", type_=BYTEA), bindparam("tok", type_=BYTEA)
    )
    session.execute(
        stmt, {"p": purpose, "email": email_normalized, "tok": token_hash, **proof.params()}
    )


def email_verify_complete(session: Session, token_hash: bytes, proof: CtxProof) -> str:
    stmt = text(f"SELECT public.email_verify_complete(:tok, {SQL_ARG})").bindparams(
        bindparam("ctx_mac", type_=BYTEA), bindparam("tok", type_=BYTEA)
    )
    return str(session.execute(stmt, {"tok": token_hash, **proof.params()}).scalar_one())


def password_reset_complete(
    session: Session, token_hash: bytes, new_password_hash: str, proof: CtxProof
) -> str:
    stmt = text(f"SELECT public.password_reset_complete(:tok, :pw, {SQL_ARG})").bindparams(
        bindparam("ctx_mac", type_=BYTEA), bindparam("tok", type_=BYTEA)
    )
    return str(
        session.execute(
            stmt, {"tok": token_hash, "pw": new_password_hash, **proof.params()}
        ).scalar_one()
    )


def password_change(
    session: Session,
    new_password_hash: str,
    new_session_id: uuid.UUID,
    new_token_hash: bytes,
    proof: CtxProof,
) -> str:
    stmt = text(f"SELECT public.password_change(:pw, :sid, :tok, {SQL_ARG})").bindparams(
        bindparam("ctx_mac", type_=BYTEA), bindparam("tok", type_=BYTEA)
    )
    return str(
        session.execute(
            stmt,
            {
                "pw": new_password_hash,
                "sid": new_session_id,
                "tok": new_token_hash,
                **proof.params(),
            },
        ).scalar_one()
    )


# --- Policies (G table) and the caller's own rows (RLS-scoped) ----------------------------------


@dataclass(frozen=True)
class PolicyDoc:
    id: uuid.UUID
    kind: str
    version: str
    effective_at: datetime
    content_sha256: bytes = b""
    is_current: bool = True


_POLICY_COLUMNS = "id, kind, version, effective_at, content_sha256, is_current"


def _policy(r: Any) -> PolicyDoc:
    return PolicyDoc(r[0], r[1], r[2], r[3], bytes(r[4]), bool(r[5]))


def current_policies(session: Session) -> dict[str, PolicyDoc]:
    rows = session.execute(
        text(
            f"SELECT {_POLICY_COLUMNS} FROM public.policy_documents "  # noqa: S608 fixed columns
            "WHERE is_current ORDER BY kind"
        )
    ).all()
    return {r[1]: _policy(r) for r in rows}


def policy_document(session: Session, kind: str, version: str) -> PolicyDoc | None:
    row = session.execute(
        text(
            f"SELECT {_POLICY_COLUMNS} FROM public.policy_documents "  # noqa: S608 fixed columns
            "WHERE kind = :k AND version = :v"
        ),
        {"k": kind, "v": version},
    ).first()
    return None if row is None else _policy(row)


def policy_acceptance_required(session: Session, scope: TenantScope) -> bool:
    return bool(
        session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM public.policy_documents d WHERE d.is_current "
                "AND NOT EXISTS (SELECT 1 FROM public.policy_acceptances a "
                "WHERE a.policy_document_id = d.id AND a.user_id = :uid))"
            ),
            {"uid": scope.user_id},
        ).scalar_one()
    )


def accept_policies(session: Session, scope: TenantScope, document_ids: list[uuid.UUID]) -> None:
    for doc_id in document_ids:
        session.execute(
            text(
                "INSERT INTO public.policy_acceptances (id, user_id, policy_document_id) "
                "VALUES (:id, :uid, :doc) ON CONFLICT (user_id, policy_document_id) DO NOTHING"
            ),
            {"id": uuid.uuid4(), "uid": scope.user_id, "doc": doc_id},
        )


@dataclass(frozen=True)
class Me:
    id: uuid.UUID
    email: str
    email_normalized: str
    role: str
    email_verified: bool


def get_me(session: Session, scope: TenantScope) -> Me | None:
    row = session.execute(
        text(
            "SELECT id, email, email_normalized, role, email_verified_at IS NOT NULL "
            "FROM public.users WHERE id = :uid"
        ),
        {"uid": scope.user_id},
    ).first()
    return None if row is None else Me(row[0], row[1], row[2], row[3], bool(row[4]))


def record_auth_failure(
    session: Session, event: str, key_hash: bytes, request_id: str | None
) -> None:
    session.execute(
        text(
            "INSERT INTO public.auth_failure_events (id, event, key_hash, request_id) "
            "VALUES (:id, :event, :key, :rid)"
        ).bindparams(bindparam("key", type_=BYTEA)),
        {"id": uuid.uuid4(), "event": event, "key": key_hash, "rid": request_id},
    )


# --- Scoped single-row access (cross-user matrix; FR-AUTH-7, NFR-SEC-2) -------------------------
# app_api holds no UPDATE/DELETE on sessions, tokens or acceptances and UPDATE only on
# users.profile_revision/updated_at (the privilege matrix asserts it); these helpers are the
# application-layer paths, and each raises NotFound for anything outside the scope.


def get_own_user(session: Session, scope: TenantScope, user_id: uuid.UUID) -> uuid.UUID:
    from app.platform.errors import NotFound

    row = session.execute(
        text("SELECT id FROM public.users WHERE id = :id AND id = :uid"),
        {"id": user_id, "uid": scope.user_id},
    ).first()
    if row is None:
        raise NotFound()
    return uuid.UUID(str(row[0]))


def bump_profile_revision(session: Session, scope: TenantScope, user_id: uuid.UUID) -> None:
    from app.platform.errors import NotFound

    row = session.execute(
        text(
            "UPDATE public.users SET profile_revision = profile_revision + 1, updated_at = now() "
            "WHERE id = :id AND id = :uid RETURNING id"
        ),
        {"id": user_id, "uid": scope.user_id},
    ).first()
    if row is None:
        raise NotFound()


def get_own_session(session: Session, scope: TenantScope, session_id: uuid.UUID) -> uuid.UUID:
    from app.platform.errors import NotFound

    row = session.execute(
        text("SELECT id FROM public.sessions WHERE id = :id AND user_id = :uid"),
        {"id": session_id, "uid": scope.user_id},
    ).first()
    if row is None:
        raise NotFound()
    return uuid.UUID(str(row[0]))


def get_own_token(session: Session, scope: TenantScope, token_id: uuid.UUID) -> uuid.UUID:
    from app.platform.errors import NotFound

    row = session.execute(
        text("SELECT id FROM public.one_time_tokens WHERE id = :id AND user_id = :uid"),
        {"id": token_id, "uid": scope.user_id},
    ).first()
    if row is None:
        raise NotFound()
    return uuid.UUID(str(row[0]))


def get_own_acceptance(session: Session, scope: TenantScope, acceptance_id: uuid.UUID) -> uuid.UUID:
    from app.platform.errors import NotFound

    row = session.execute(
        text("SELECT id FROM public.policy_acceptances WHERE id = :id AND user_id = :uid"),
        {"id": acceptance_id, "uid": scope.user_id},
    ).first()
    if row is None:
        raise NotFound()
    return uuid.UUID(str(row[0]))


def token_verify(session: Session, purpose: str, token_hash: bytes) -> bool:
    """Read-only definer ``token_verify`` (no proof; boolean only, 3.6)."""
    return bool(
        session.execute(
            text("SELECT public.token_verify(:p, :h)").bindparams(bindparam("h", type_=BYTEA)),
            {"p": purpose, "h": token_hash},
        ).scalar_one()
    )
