"""Golden route -> policy table (RG5; API_SPEC 2, NFR-SEC-1.1, FR-AUTH-2.1).

``test_route_policies.py`` proves every route declares exactly ONE policy; this file pins WHICH
one. ``EXPECTED`` is the deliberate, reviewed mapping ``(method, path) -> Policy`` for every
API route. Any new route, removed route, renamed path, added method or changed policy fails
here until this table is updated in the same change, so a weakened policy (for example
``VERIFIED_REAUTH`` -> ``VERIFIED`` on export) cannot slip through as a side effect.

Framework routes (FastAPI docs, local/test only) carry no policy and are pinned separately.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from app.main import create_app
from app.platform.policies import FRAMEWORK_PUBLIC_PATHS, Policy, iter_routes, route_policy
from fastapi.routing import APIRoute

P = Policy

_PROFILE_COLLECTIONS = ("skills", "experiences", "educations", "projects", "credentials", "links")

EXPECTED: dict[tuple[str, str], Policy] = {
    # ops + meta
    ("GET", "/healthz"): P.PUBLIC,
    ("GET", "/readyz"): P.PUBLIC,
    ("GET", "/api/v1/meta/features"): P.PUBLIC,
    # identity (EP-AUTH)
    ("POST", "/api/v1/auth/register"): P.PUBLIC,
    ("POST", "/api/v1/auth/verify-email"): P.PUBLIC,
    ("POST", "/api/v1/auth/resend-verification"): P.PUBLIC,
    ("POST", "/api/v1/auth/login"): P.PUBLIC,
    ("POST", "/api/v1/auth/logout"): P.SESSION,
    ("GET", "/api/v1/auth/session"): P.SESSION,
    ("POST", "/api/v1/auth/password/forgot"): P.PUBLIC,
    ("POST", "/api/v1/auth/password/reset"): P.PUBLIC,
    ("POST", "/api/v1/auth/reauth"): P.SESSION,
    ("POST", "/api/v1/me/password"): P.VERIFIED_REAUTH,
    # policies (EP-PRIV-06..08)
    ("GET", "/api/v1/policies/current"): P.PUBLIC,
    ("GET", "/api/v1/policies/{kind}/{version}"): P.PUBLIC,
    ("POST", "/api/v1/me/policy-acceptances"): P.SESSION,
    ("GET", "/api/v1/me/policy-acceptances"): P.VERIFIED,
    # profile (EP-PROF)
    ("GET", "/api/v1/me/profile"): P.VERIFIED,
    ("PATCH", "/api/v1/me/profile"): P.VERIFIED,
    **{
        key: P.VERIFIED
        for c in _PROFILE_COLLECTIONS
        for key in (
            ("GET", f"/api/v1/me/profile/{c}"),
            ("POST", f"/api/v1/me/profile/{c}"),
            ("PATCH", f"/api/v1/me/profile/{c}/{{fact_id}}"),
            ("DELETE", f"/api/v1/me/profile/{c}/{{fact_id}}"),
        )
    },
    # jobs (EP-JOB)
    ("GET", "/api/v1/jobs"): P.VERIFIED,
    ("GET", "/api/v1/jobs/{job_id}"): P.VERIFIED,
    ("GET", "/api/v1/jobs/{job_id}/match"): P.VERIFIED,
    ("PUT", "/api/v1/jobs/{job_id}/state"): P.VERIFIED,
    ("POST", "/api/v1/jobs/{job_id}/reports"): P.VERIFIED,
    # privacy (EP-PRIV-03..05)
    ("GET", "/api/v1/me/export"): P.VERIFIED_REAUTH,
    ("POST", "/api/v1/me/deletion"): P.VERIFIED_REAUTH,
    ("POST", "/api/v1/me/deletion-status"): P.PUBLIC,
}

# Exact count, so a dict-comprehension slip in EXPECTED itself cannot hide a route.
EXPECTED_COUNT = 51

EXPECTED_FRAMEWORK: dict[str, frozenset[str]] = {
    "/openapi.json": frozenset({"GET", "HEAD"}),
    "/docs": frozenset({"GET", "HEAD"}),
    "/docs/oauth2-redirect": frozenset({"GET", "HEAD"}),
    "/redoc": frozenset({"GET", "HEAD"}),
}


def actual_table(app: object) -> dict[tuple[str, str], Policy | None]:
    table: dict[tuple[str, str], Policy | None] = {}
    for route in iter_routes(app):
        if not isinstance(route.original_route, APIRoute):
            continue
        for method in sorted(route.methods or ()):
            key = (method, str(route.path))
            assert key not in table, f"duplicate route {key}"
            table[key] = route_policy(route)
    return table


def _framework(app: object) -> dict[str, frozenset[str]]:
    return {
        str(r.path): frozenset(r.methods or ())
        for r in iter_routes(app)
        if not isinstance(r.original_route, APIRoute)
    }


def _diff(actual: dict[tuple[str, str], Policy | None]) -> list[str]:
    out: list[str] = []
    for key in sorted(set(actual) | set(EXPECTED)):
        want, got = EXPECTED.get(key), actual.get(key)
        if key not in actual:
            out.append(f"missing route {key} (expected {want})")
        elif key not in EXPECTED:
            out.append(f"NEW route {key} with policy {got}: add it to EXPECTED deliberately")
        elif want != got:
            out.append(f"policy changed for {key}: expected {want}, found {got}")
    return out


def test_expected_table_is_self_consistent() -> None:
    assert len(EXPECTED) == EXPECTED_COUNT
    assert all(isinstance(p, Policy) for p in EXPECTED.values())


@pytest.mark.parametrize("app_env", ["test", "development", "staging"])
def test_route_policy_table_matches_the_golden_table(
    app_env: str, staging_env: Callable[..., None], set_env: Callable[..., None]
) -> None:
    if app_env == "staging":
        staging_env()
    else:
        set_env(APP_ENV=app_env)
    app = create_app()
    assert _diff(actual_table(app)) == []


def test_framework_routes_are_exactly_the_docs_routes() -> None:
    app = create_app()
    framework = _framework(app)
    assert framework == EXPECTED_FRAMEWORK
    assert set(framework) <= FRAMEWORK_PUBLIC_PATHS


# --- Negative controls: the comparison really fails on drift ---------------------------------


def test_golden_table_detects_a_new_route() -> None:
    from app.platform.policies import policy

    app = create_app()
    app.add_api_route(
        "/api/v1/new-fake", lambda: {}, methods=["GET"], dependencies=[policy(P.PUBLIC)]
    )
    assert _diff(actual_table(app)) == [
        "NEW route ('GET', '/api/v1/new-fake') with policy public: add it to EXPECTED deliberately"
    ]


def test_golden_table_detects_a_changed_policy() -> None:
    app = create_app()
    actual = actual_table(app)
    actual[("GET", "/api/v1/me/export")] = P.VERIFIED  # simulated weakening
    del actual[("GET", "/healthz")]
    assert _diff(actual) == [
        "policy changed for ('GET', '/api/v1/me/export'): expected verified_reauth, found verified",
        "missing route ('GET', '/healthz') (expected public)",
    ]
