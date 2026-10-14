"""NFR-SEC-4.2: no permissive CORS. The API is same-origin by design (the edge rewrites /api to
the API), so it sends NO ``Access-Control-*`` header to any origin and never reflects
``Origin``: not on simple requests, not on preflight ``OPTIONS``, not on errors, and not on a
credentialed (cookie) request. Even the configured SPA origin (``ALLOWED_ORIGINS``, used only
for the CSRF origin check) gets no CORS grant.

Negative control: the same checker run against a throwaway app WITH a permissive
``CORSMiddleware`` reports the grant and the reflection, so a green result is meaningful.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from tests.integration.identity.conftest import (
    IdentityEnv,
    ienv,
    login,
    register_and_verify,
)

__all__ = ["ienv"]

FOREIGN = ("https://evil.example", "null", "http://localhost:5173.evil.example")
CONFIGURED = "http://localhost:5173"  # the default ALLOWED_ORIGINS entry

ROUTES = (
    ("GET", "/healthz"),
    ("GET", "/api/v1/meta/features"),
    ("GET", "/api/v1/policies/current"),
    ("GET", "/api/v1/auth/session"),
    ("GET", "/api/v1/jobs"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/me/deletion"),
    ("GET", "/api/v1/no-such-route"),
)


def cors_problems(response: object, origin: str) -> list[str]:
    """Every CORS grant or Origin reflection in a response (empty list = none)."""
    problems: list[str] = []
    for name, value in response.headers.items():  # type: ignore[attr-defined]
        lowered = name.lower()
        if lowered.startswith("access-control-"):
            problems.append(f"{lowered}: {value}")
        elif lowered == "vary" and "origin" in value.lower():
            problems.append(f"vary: {value}")
        elif origin != "null" and origin in value:
            problems.append(f"origin reflected in {lowered}")
    return problems


def _preflight(client: TestClient, path: str, method: str, origin: str) -> object:
    return client.options(
        path,
        headers={
            "origin": origin,
            "access-control-request-method": method,
            "access-control-request-headers": "content-type, x-csrf-token",
        },
    )


@pytest.mark.req("NFR-SEC-4.2")
@pytest.mark.sec("SEC-HDR-02")
@pytest.mark.parametrize("origin", [*FOREIGN, CONFIGURED])
def test_nfr_sec_4_2__no_cors_grant_on_simple_or_preflight_requests(
    client: TestClient, origin: str
) -> None:
    for method, path in ROUTES:
        # No database here: DB-backed routes answer 503; error responses must not grant either.
        r = client.request(method, path, headers={"origin": origin})
        assert cors_problems(r, origin) == [], (method, path, origin)
        pre = _preflight(client, path, method, origin)
        assert cors_problems(pre, origin) == [], ("OPTIONS", path, origin)


@pytest.mark.req("NFR-SEC-4.2")
@pytest.mark.db
def test_nfr_sec_4_2__credentialed_request_from_a_foreign_origin_gets_no_grant(
    ienv: IdentityEnv,
) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "cors@example.test")
        login(client, "cors@example.test")
        for path in ("/api/v1/auth/session", "/api/v1/me/profile", "/api/v1/jobs"):
            for origin in FOREIGN:
                r = client.get(path, headers={"origin": origin})
                assert r.status_code < 500, (path, r.status_code)
                assert cors_problems(r, origin) == [], (path, origin)
                pre = _preflight(client, path, "GET", origin)
                assert cors_problems(pre, origin) == [], ("OPTIONS", path, origin)


def test_negative_control_the_checker_detects_a_permissive_cors_app() -> None:
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=".*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/x")
    def x() -> dict[str, str]:
        return {}

    with TestClient(app) as bad:
        origin = FOREIGN[0]
        simple = cors_problems(bad.get("/x", headers={"origin": origin}), origin)
        assert any(p.startswith("access-control-allow-origin") for p in simple), simple
        assert any("origin reflected" in p or origin in p for p in simple), simple
        pre = cors_problems(_preflight(bad, "/x", "GET", origin), origin)
        assert any(p.startswith("access-control-allow-methods") for p in pre), pre
