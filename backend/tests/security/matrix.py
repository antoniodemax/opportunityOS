"""Cross-user matrix generator (P1-T08 acceptance 5; ADR 0004 item 3, NFR-SEC-2.2).

Each later task that adds a class U/C table registers a ``MatrixResource`` in ``RESOURCES``
(key = schema-qualified table name, as in ``app.platform.registry.USER_OWNED``):
- ``create(db, owner)`` writes one row owned by ``owner`` through the application layer and
  returns its id;
- ``snapshot(db, row_id)`` returns the stored row (read as the superuser), None when gone;
- ``read``/``update``/``delete(session, scope, row_id)`` call the real repository/service and
  must raise ``NotFound`` (404) when the row is not the scope's.

``matrix_failures`` runs read, update and delete as user B against user A's row and reports
anything other than ``NotFound`` plus any change to A's row. ``matrix_factory`` yields the
session factory for a mode: ``app_api`` (RLS on) or a test-only BYPASSRLS member of ``app_api``
(RLS off, proving the application filter alone holds).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

from app.identity import repo as identity_repo
from app.jobs import repo as jobs_repo
from app.platform.db import create_db_engine, session_factory
from app.platform.errors import NotFound
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction
from app.profile import repo as profile_repo
from app.profile import schemas as profile_schemas
from app.profile import service as profile_service
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from tests.integration.conftest import Db, add_user

Operation = Callable[[Session, TenantScope, uuid.UUID], object]


@dataclass(frozen=True)
class MatrixResource:
    table: str
    create: Callable[[Db, uuid.UUID], uuid.UUID]
    snapshot: Callable[[Db, uuid.UUID], object]
    read: Operation
    update: Operation
    delete: Operation


# --- P1-T09/T10 identity resources -------------------------------------------------------------
# app_api has no UPDATE/DELETE on sessions, tokens or acceptances and UPDATE only on
# users.profile_revision (privilege matrix, SEC-DB-09). Where no write path exists, the
# "update"/"delete" operations exercise the only application path (the scoped lookup that
# precedes any write) and must still be NotFound for another user's row.


def _admin_rows(db: Db, sql: str) -> list[tuple[object, ...]]:
    from sqlalchemy import create_engine, pool

    engine = create_engine(db.url("postgres"), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            return [tuple(r) for r in conn.execute(text(sql))]
    finally:
        engine.dispose()


def _create_user(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    return owner


def _create_session(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    sid = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(owner)})
        conn.execute(
            text(
                "INSERT INTO public.sessions (id, user_id, token_hash, idle_expires_at, "
                "absolute_expires_at) VALUES (:id, :u, :h, now() + interval '30 minutes', "
                "now() + interval '8 hours')"
            ),
            {"id": sid, "u": owner, "h": secrets.token_bytes(32)},
        )
    return sid


def _create_token(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    tid = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(owner)})
        conn.execute(
            text(
                "INSERT INTO public.one_time_tokens (id, user_id, purpose, token_hash, "
                "expires_at) VALUES (:id, :u, 'verify_email', :h, now() + interval '1 hour')"
            ),
            {"id": tid, "u": owner, "h": secrets.token_bytes(32)},
        )
    return tid


def _create_acceptance(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    aid = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(owner)})
        conn.execute(
            text(
                "INSERT INTO public.policy_acceptances (id, user_id, policy_document_id) "
                "SELECT :id, :u, d.id FROM public.policy_documents d "
                "WHERE d.kind = 'terms' AND d.is_current"
            ),
            {"id": aid, "u": owner},
        )
    return aid


def _snapshot(table: str) -> Callable[[Db, uuid.UUID], object]:
    def snap(db: Db, row_id: uuid.UUID) -> object:
        found = _admin_rows(db, f"SELECT * FROM public.{table} WHERE id = '{row_id}'")  # noqa: S608
        return found[0] if found else None

    return snap


RESOURCES: dict[str, MatrixResource] = {
    "public.users": MatrixResource(
        "public.users",
        _create_user,
        _snapshot("users"),
        identity_repo.get_own_user,
        identity_repo.bump_profile_revision,
        identity_repo.get_own_user,
    ),
    "public.sessions": MatrixResource(
        "public.sessions",
        _create_session,
        _snapshot("sessions"),
        identity_repo.get_own_session,
        identity_repo.get_own_session,
        identity_repo.get_own_session,
    ),
    "public.one_time_tokens": MatrixResource(
        "public.one_time_tokens",
        _create_token,
        _snapshot("one_time_tokens"),
        identity_repo.get_own_token,
        identity_repo.get_own_token,
        identity_repo.get_own_token,
    ),
    "public.policy_acceptances": MatrixResource(
        "public.policy_acceptances",
        _create_acceptance,
        _snapshot("policy_acceptances"),
        identity_repo.get_own_acceptance,
        identity_repo.get_own_acceptance,
        identity_repo.get_own_acceptance,
    ),
}


# --- P1-T12 profile resources -------------------------------------------------------------------
# Facts are created, read, updated and deleted through ``app.profile.service`` (the route layer
# calls exactly these). ``profiles`` is 1:1 with the user (key = user_id), so its row id is the
# owner's user id and its operations are the scoped single-row repository paths.

_FACT_SAMPLES: dict[str, tuple[dict[str, object], dict[str, object]]] = {
    "skills": ({"name": "Python"}, {"name": "Changed"}),
    "experiences": (
        {"title": "Dev", "company": "Acme", "start_date": "2020-01-01"},
        {"title": "Changed"},
    ),
    "educations": ({"institution": "Uni"}, {"institution": "Changed"}),
    "projects": ({"name": "P", "url": "https://p.example"}, {"name": "Changed"}),
    "credentials": ({"name": "C"}, {"name": "Changed"}),
    "links": ({"label": "L", "url": "https://l.example"}, {"label": "Changed"}),
}


def _create_profile(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    scope = scope_for(owner)
    with scoped_transaction(db.factory("app_api"), scope) as session:
        profile_service.update_preferences(
            session, scope, profile_schemas.PreferencesPatch(headline="Original")
        )
    return owner


def _profile_snapshot(db: Db, owner: uuid.UUID) -> object:
    found = _admin_rows(db, f"SELECT * FROM public.profiles WHERE user_id = '{owner}'")  # noqa: S608
    return found[0] if found else None


def _fact_resource(collection: str) -> MatrixResource:
    create_body, update_body = _FACT_SAMPLES[collection]

    def create(db: Db, owner: uuid.UUID) -> uuid.UUID:
        add_user(db, owner)
        scope = scope_for(owner)
        body = profile_schemas.IN_MODELS[collection].model_validate(create_body)
        with scoped_transaction(db.factory("app_api"), scope) as session:
            return profile_service.create_fact(session, scope, collection, body).id

    def read(session: Session, scope: TenantScope, row_id: uuid.UUID) -> object:
        return profile_service.get_fact(session, scope, collection, row_id)

    def update(session: Session, scope: TenantScope, row_id: uuid.UUID) -> object:
        patch = profile_schemas.PATCH_MODELS[collection].model_validate(update_body)
        return profile_service.update_fact(session, scope, collection, row_id, patch)

    def delete(session: Session, scope: TenantScope, row_id: uuid.UUID) -> object:
        profile_service.delete_fact(session, scope, collection, row_id)
        return None

    table = f"public.{profile_schemas.TABLES[collection]}"
    return MatrixResource(
        table, create, _snapshot(profile_schemas.TABLES[collection]), read, update, delete
    )


RESOURCES.update(
    {
        "public.profiles": MatrixResource(
            "public.profiles",
            _create_profile,
            _profile_snapshot,
            profile_repo.get_profile_row,
            profile_repo.touch_profile_row,
            profile_repo.delete_profile_row,
        ),
        **{
            f"public.{profile_schemas.TABLES[c]}": _fact_resource(c)
            for c in profile_schemas.COLLECTIONS
        },
    }
)


# --- P1-T19/T20 jobs resources -------------------------------------------------------------------
# Rows are written through ``app.jobs.repo`` (the service layer calls exactly these). The two
# composite-key tables (job_user_states, match_results) use the job id as the row id; each test
# inserts its own job, so the job id identifies user A's row. app_api has no UPDATE/DELETE on
# job_reports, so its update/delete operations are the scoped lookup that precedes any write.


def _create_job(db: Db) -> uuid.UUID:
    job_id = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(
            text(
                "INSERT INTO public.jobs (id, source_id, source_job_id, title, company, "
                "canonical_url, fetched_at, last_seen_at, raw_hash, dedup_key) SELECT :id, s.id, "
                ":sj, 'Engineer', 'Acme', 'https://jobicy.com/jobs/1', now(), now(), :h, 'k' "
                "FROM public.sources s WHERE s.key = 'jobicy'"
            ),
            {"id": job_id, "sj": job_id.hex, "h": secrets.token_bytes(32)},
        )
    return job_id


def _job_snapshot(table: str) -> Callable[[Db, uuid.UUID], object]:
    def snap(db: Db, job_id: uuid.UUID) -> object:
        found = _admin_rows(db, f"SELECT * FROM public.{table} WHERE job_id = '{job_id}'")  # noqa: S608
        return tuple(found) if found else None

    return snap


def _create_state(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    job_id = _create_job(db)
    scope = scope_for(owner)
    with scoped_transaction(db.factory("app_api"), scope) as session:
        jobs_repo.set_state(session, scope, job_id, saved=True, dismissed=False)
    return job_id


def _create_report(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    job_id = _create_job(db)
    scope = scope_for(owner)
    with scoped_transaction(db.factory("app_api"), scope) as session:
        row = jobs_repo.create_report(session, scope, job_id, "spam", None)
    return uuid.UUID(str(row["id"]))


def _create_match(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    job_id = _create_job(db)
    scope = scope_for(owner)
    with scoped_transaction(db.factory("app_api"), scope) as session:
        jobs_repo.store_match(
            session,
            scope,
            job_id,
            algo_version="fit-1",
            profile_revision=0,
            job_raw_hash=secrets.token_bytes(32),
            fit_score=None,
            components=[],
            eligibility={"overall": "unknown", "constraints": []},
        )
    return job_id


RESOURCES.update(
    {
        "public.job_user_states": MatrixResource(
            "public.job_user_states",
            _create_state,
            _job_snapshot("job_user_states"),
            jobs_repo.get_state,
            jobs_repo.update_own_state,
            jobs_repo.delete_own_state,
        ),
        "public.job_reports": MatrixResource(
            "public.job_reports",
            _create_report,
            _snapshot("job_reports"),
            jobs_repo.get_report,
            jobs_repo.get_report,
            jobs_repo.get_report,
        ),
        "public.match_results": MatrixResource(
            "public.match_results",
            _create_match,
            _job_snapshot("match_results"),
            jobs_repo.get_match_row,
            jobs_repo.get_match_row,
            jobs_repo.delete_own_match,
        ),
    }
)


class Mode(StrEnum):
    RLS_ENABLED = "rls_enabled"
    RLS_DISABLED = "rls_disabled"


def scope_for(user_id: uuid.UUID) -> TenantScope:
    """A scope as the request path builds it (verified session principal)."""
    return TenantScope.of(
        RequestContext(
            user_id=user_id,
            role="user",
            session_id=uuid.uuid4(),
            email_verified=True,
            reauth_at=None,
        )
    )


@contextmanager
def matrix_factory(db: Db, mode: Mode) -> Iterator[sessionmaker[Session]]:
    if mode is Mode.RLS_ENABLED:
        yield db.factory("app_api")
        return
    role = f"oos_t_bypass_{secrets.token_hex(6)}"
    password = secrets.token_urlsafe(24)
    db.cluster.admin_exec(
        f"CREATE ROLE {role} LOGIN BYPASSRLS PASSWORD '{password}' IN ROLE app_api"
    )
    url = make_url(db.url("app_api")).set(username=role, password=password)
    engine = create_db_engine(url.render_as_string(False), pool_size=2, max_overflow=0)
    try:
        yield session_factory(engine)
    finally:
        engine.dispose()
        db.cluster.admin_exec(f"DROP ROLE {role}")


def matrix_failures(db: Db, factory: sessionmaker[Session], resource: MatrixResource) -> list[str]:
    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    row_id = resource.create(db, user_a)
    before = resource.snapshot(db, row_id)
    failures: list[str] = []
    if before is None:
        return ["create: user A's row was not stored"]
    for name, op in (
        ("read", resource.read),
        ("update", resource.update),
        ("delete", resource.delete),
    ):
        try:
            scope_b = scope_for(user_b)
            with scoped_transaction(factory, scope_b) as session:
                op(session, scope_b, row_id)
        except NotFound:
            continue
        except Exception as exc:  # any other outcome is a matrix failure, reported by class
            failures.append(f"{name}: raised {type(exc).__name__} (expected NotFound)")
            continue
        failures.append(f"{name}: user B got user A's row (expected NotFound)")
    if resource.snapshot(db, row_id) != before:
        failures.append("user A's row changed or vanished")
    return failures
