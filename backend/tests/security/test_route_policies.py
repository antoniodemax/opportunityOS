"""Route policies (P1-T08 acceptance 2, 3, 7; API_SPEC 2, NFR-SEC-1.1, FR-AUTH-2.1, D8)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from app.main import create_app
from app.platform.policies import (
    Policy,
    current_context,
    iter_routes,
    policy,
    route_policy,
    undeclared_routes,
)
from app.platform.tenancy import RequestContext
from fastapi import FastAPI
from fastapi.testclient import TestClient

# --- Acceptance 3: every route declares exactly one policy -------------------------------------


@pytest.mark.parametrize("app_env", ["test", "development", "staging"])
def test_every_route_declares_a_policy(
    app_env: str, staging_env: Callable[..., None], set_env: Callable[..., None]
) -> None:
    if app_env == "staging":
        staging_env()
    else:
        set_env(APP_ENV=app_env)
    app = create_app()
    assert app.routes, "no routes enumerated"
    assert undeclared_routes(app) == []


def test_enumeration_fails_on_a_deliberately_unprotected_route() -> None:
    app = create_app()
    app.add_api_route("/api/v1/unprotected-fake", lambda: {"ok": True}, methods=["GET"])
    assert undeclared_routes(app) == ["GET /api/v1/unprotected-fake"]


def test_enumeration_fails_on_two_conflicting_policies() -> None:
    app = create_app()
    app.add_api_route(
        "/api/v1/double-fake",
        lambda: {"ok": True},
        methods=["GET"],
        dependencies=[policy(Policy.PUBLIC), policy(Policy.VERIFIED)],
    )
    assert undeclared_routes(app) == ["GET /api/v1/double-fake"]


def test_existing_routes_are_public() -> None:
    app = create_app()
    found = {
        r.path: route_policy(r)
        for r in iter_routes(app)
        if r.path in {"/healthz", "/readyz", "/api/v1/meta/features"}
    }
    assert found == {
        "/healthz": Policy.PUBLIC,
        "/readyz": Policy.PUBLIC,
        "/api/v1/meta/features": Policy.PUBLIC,
    }


# --- Acceptance 2 and 7: behaviour and status codes --------------------------------------------


def _ctx(**overrides: object) -> RequestContext:
    values: dict[str, object] = {
        "user_id": uuid.uuid4(),
        "role": "user",
        "session_id": uuid.uuid4(),
        "email_verified": True,
        "reauth_at": None,
        "policy_acceptance_required": False,
    }
    values.update(overrides)
    return RequestContext(**values)  # type: ignore[arg-type]


def _policy_app(*, admin_api: bool, set_env: Callable[..., None]) -> FastAPI:
    set_env(ADMIN_API_ENABLED="true" if admin_api else "false")
    app = create_app()
    for p in Policy:
        app.add_api_route(
            f"/api/v1/probe/{p.value}",
            lambda: {"ok": True},
            methods=["GET"],
            dependencies=[policy(p)],
        )
    return app


@pytest.fixture
def probe(set_env: Callable[..., None]) -> Iterator[Callable[..., tuple[int, str | None]]]:
    clients: list[TestClient] = []

    def _call(
        p: Policy, ctx: RequestContext | None, *, admin_api: bool = True
    ) -> tuple[int, str | None]:
        app = _policy_app(admin_api=admin_api, set_env=set_env)
        app.dependency_overrides[current_context] = lambda: ctx
        client = TestClient(app, raise_server_exceptions=False)
        clients.append(client)
        response = client.get(f"/api/v1/probe/{p.value}")
        code = response.json().get("error", {}).get("code") if response.status_code >= 400 else None
        return response.status_code, code

    yield _call
    for c in clients:
        c.close()


def _fresh() -> datetime:
    return datetime.now(UTC) - timedelta(minutes=1)


def _stale() -> datetime:
    return datetime.now(UTC) - timedelta(minutes=5, seconds=1)


CASES: list[tuple[Policy, dict[str, object] | None, int, str | None]] = [
    (Policy.PUBLIC, None, 200, None),
    (Policy.SESSION, None, 401, "UNAUTHENTICATED"),
    (Policy.SESSION, {"email_verified": False}, 200, None),
    (Policy.VERIFIED, None, 401, "UNAUTHENTICATED"),
    (Policy.VERIFIED, {"email_verified": False}, 403, "EMAIL_NOT_VERIFIED"),
    (Policy.VERIFIED, {"policy_acceptance_required": True}, 403, "POLICY_ACCEPTANCE_REQUIRED"),
    (Policy.VERIFIED, {}, 200, None),
    (Policy.VERIFIED_REAUTH, None, 401, "UNAUTHENTICATED"),
    (Policy.VERIFIED_REAUTH, {"email_verified": False}, 403, "EMAIL_NOT_VERIFIED"),
    (Policy.VERIFIED_REAUTH, {}, 401, "REAUTH_REQUIRED"),
    (Policy.VERIFIED_REAUTH, {"reauth_at": "stale"}, 401, "REAUTH_REQUIRED"),
    (Policy.VERIFIED_REAUTH, {"reauth_at": "fresh"}, 200, None),
    (Policy.ADMIN, None, 401, "UNAUTHENTICATED"),
    (Policy.ADMIN, {}, 403, "FORBIDDEN"),
    (Policy.ADMIN, {"role": "admin", "email_verified": False}, 403, "EMAIL_NOT_VERIFIED"),
    (Policy.ADMIN, {"role": "admin"}, 200, None),
    (Policy.ADMIN_REAUTH, {}, 403, "FORBIDDEN"),
    (Policy.ADMIN_REAUTH, {"role": "admin"}, 401, "REAUTH_REQUIRED"),
    (Policy.ADMIN_REAUTH, {"role": "admin", "reauth_at": "stale"}, 401, "REAUTH_REQUIRED"),
    (Policy.ADMIN_REAUTH, {"role": "admin", "reauth_at": "fresh"}, 200, None),
]


@pytest.mark.parametrize(("p", "ctx", "status", "code"), CASES)
def test_policy_status_codes(
    probe: Callable[..., tuple[int, str | None]],
    p: Policy,
    ctx: dict[str, object] | None,
    status: int,
    code: str | None,
) -> None:
    context = None
    if ctx is not None:
        values = dict(ctx)
        if values.get("reauth_at") == "fresh":
            values["reauth_at"] = _fresh()
        elif values.get("reauth_at") == "stale":
            values["reauth_at"] = _stale()
        context = _ctx(**values)
    assert probe(p, context) == (status, code)


@pytest.mark.parametrize("p", [Policy.ADMIN, Policy.ADMIN_REAUTH])
@pytest.mark.parametrize(
    "ctx", [None, {"role": "user"}, {"role": "admin", "reauth_at": "fresh"}], ids=str
)
def test_admin_routes_are_not_found_when_admin_api_is_off(
    probe: Callable[..., tuple[int, str | None]], p: Policy, ctx: dict[str, object] | None
) -> None:
    context = None
    if ctx is not None:
        values = dict(ctx)
        if values.get("reauth_at") == "fresh":
            values["reauth_at"] = _fresh()
        context = _ctx(**values)
    assert probe(p, context, admin_api=False) == (404, "NOT_FOUND")


def test_admin_routes_stay_enumerated_when_admin_api_is_off(
    set_env: Callable[..., None],
) -> None:
    app = _policy_app(admin_api=False, set_env=set_env)
    policies = {route_policy(r) for r in iter_routes(app)}
    assert {Policy.ADMIN, Policy.ADMIN_REAUTH} <= policies
    assert undeclared_routes(app) == []


def test_default_context_is_anonymous(set_env: Callable[..., None]) -> None:
    """Without a session cookie every non-public route answers 401 (no lookup is attempted)."""
    app = _policy_app(admin_api=True, set_env=set_env)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/api/v1/probe/public").status_code == 200
        response = client.get("/api/v1/probe/verified")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"
