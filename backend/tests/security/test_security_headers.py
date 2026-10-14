"""API security headers on EVERY response (P1-T26; NFR-SEC-4, API_SPEC 1.9, SECURITY.md 7).

The API serves JSON only, so its CSP is the lock-down policy ``default-src 'none';
frame-ancestors 'none'`` (no document context is ever legitimate). Headers must be present on
success, error (401/403/404/405/422/500/503), health and unmatched-route responses alike, and a
route's own ``Cache-Control``/``Referrer-Policy`` (stricter by construction) is kept. HSTS is
sent only in deployed environments (staging/production), where TLS terminates at the edge; over
local plain HTTP it is meaningless. The deployed-edge header test (staging) is BLOCKED on B-02 /
B-08 (no staging exists).
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from app.main import create_app
from app.platform.policies import Policy, policy
from app.platform.security_headers import API_CSP, HSTS_VALUE
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from tests.integration.identity.conftest import (
    PASSWORD,
    IdentityEnv,
    headers,
    ienv,
    login,
    register_and_verify,
)

__all__ = ["ienv"]  # fixture re-export for the export streaming test

pytestmark = [pytest.mark.sec("SEC-HDR-02"), pytest.mark.sec("SEC-HDR-03")]

ALWAYS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
    "referrer-policy": "no-referrer",
}


def _assert_api_headers(r: object, *, cache: str = "no-store") -> None:
    headers = r.headers  # type: ignore[attr-defined]
    for name, value in ALWAYS.items():
        assert headers.get(name) == value, (name, headers.get(name), r)
    assert headers.get("cache-control") == cache
    assert "unsafe-inline" not in headers["content-security-policy"]
    assert headers.get("x-request-id")  # the context middleware still runs


def _with_probe_routes(app: FastAPI) -> FastAPI:
    def boom() -> None:
        raise RuntimeError("probe: unexpected failure")

    def cacheable(response: Response) -> dict[str, bool]:
        response.headers["Cache-Control"] = "private, max-age=5"
        return {"ok": True}

    app.add_api_route(
        "/api/v1/_probe/boom", boom, methods=["GET"], dependencies=[policy(Policy.PUBLIC)]
    )
    app.add_api_route(
        "/api/v1/_probe/cacheable",
        cacheable,
        methods=["GET"],
        dependencies=[policy(Policy.PUBLIC)],
    )
    return app


@pytest.fixture
def probe_client() -> TestClient:
    return TestClient(_with_probe_routes(create_app()), raise_server_exceptions=False)


def test_constants_match_the_documented_policy() -> None:
    assert ALWAYS["content-security-policy"] == API_CSP
    assert HSTS_VALUE.startswith("max-age=")
    assert int(HSTS_VALUE.split("=")[1].split(";")[0]) >= 31_536_000  # >= 1 year


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/healthz", 200),
        ("GET", "/readyz", 503),  # no database configured in this app: not ready
        ("GET", "/api/v1/meta/features", 200),
        ("GET", "/api/v1/jobs", 401),  # authenticated route without a session
        ("GET", "/api/v1/me/profile", 401),
        ("GET", "/api/v1/no-such-route", 404),
        ("GET", "/no-such-root-route", 404),
        ("DELETE", "/healthz", 405),
        ("GET", "/api/v1/jobs/not-a-uuid", 401),
        ("POST", "/api/v1/auth/login", 403),  # unsafe method without Origin: refused
    ],
)
def test_every_response_carries_the_api_security_headers(
    client: TestClient, method: str, path: str, status: int
) -> None:
    r = client.request(method, path)
    assert r.status_code == status, (path, r.status_code, r.text)
    _assert_api_headers(r)


def test_validation_error_and_unhandled_500_carry_the_headers(probe_client: TestClient) -> None:
    r = probe_client.get("/api/v1/_probe/boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "INTERNAL_ERROR"
    _assert_api_headers(r)
    bad = probe_client.post(
        "/api/v1/auth/login",
        content=b"{not json",
        headers={"content-type": "application/json", "origin": "http://localhost:5173"},
    )
    assert bad.status_code in (400, 403, 422), bad.text
    _assert_api_headers(bad)


def test_route_cache_control_is_kept_not_overwritten(probe_client: TestClient) -> None:
    r = probe_client.get("/api/v1/_probe/cacheable")
    assert r.status_code == 200
    _assert_api_headers(r, cache="private, max-age=5")


def test_headers_are_not_duplicated(client: TestClient) -> None:
    r = client.get("/api/v1/meta/features")  # the route itself also sets Cache-Control
    for name in (*ALWAYS, "cache-control"):
        assert len(r.headers.get_list(name)) == 1, name


def test_no_hsts_in_local_environments(client: TestClient) -> None:
    assert "strict-transport-security" not in client.get("/healthz").headers


def test_hsts_in_deployed_environments(
    deployed_env: Callable[..., None],
) -> None:
    deployed_env()
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        for path in ("/healthz", "/api/v1/no-such-route", "/api/v1/jobs"):
            r = c.get(path)
            assert r.headers.get("strict-transport-security") == HSTS_VALUE, path
            _assert_api_headers(r)


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
def test_local_docs_have_no_json_csp_but_keep_nosniff_and_xfo(
    set_env: Callable[..., None], path: str
) -> None:
    """Review L5: the CSP exemption is ONLY the JSON lock-down CSP on the local docs pages."""
    set_env(APP_ENV="development")
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        r = c.get(path)
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/html")
        assert "content-security-policy" not in r.headers
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "no-referrer"
        # every other route in the same app still gets the JSON CSP
        _assert_api_headers(c.get("/healthz"))


def test_deployed_apps_mount_no_docs_and_exempt_nothing(
    deployed_env: Callable[..., None],
) -> None:
    deployed_env()
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            r = c.get(path)
            assert r.status_code == 404, path
            _assert_api_headers(r)


@pytest.mark.db
def test_streaming_export_response_carries_the_headers(ienv: IdentityEnv) -> None:
    """Review L5: the StreamingResponse of GET /me/export (EP-PRIV-03) passes the middleware."""
    with ienv.client() as client:
        register_and_verify(ienv, client, "hdr-export@example.test")
        csrf = login(client, "hdr-export@example.test")
        r = client.post("/api/v1/auth/reauth", json={"password": PASSWORD}, headers=headers(csrf))
        assert r.status_code == 204, r.text
        r = client.get("/api/v1/me/export", headers={"sec-fetch-site": "same-origin"})
        assert r.status_code == 200, r.text
        assert r.headers["content-disposition"].startswith("attachment;")
        _assert_api_headers(r)
        assert r.json()  # the streamed body is complete JSON


def test_negative_control_without_the_middleware_headers_are_missing() -> None:
    """Shows the assertions bite: an app without the middleware fails them."""
    bare = FastAPI()

    @bare.get("/x")
    def x() -> dict[str, bool]:
        return {"ok": True}

    r = TestClient(bare).get("/x")
    assert "x-content-type-options" not in r.headers
    with pytest.raises(AssertionError):
        _assert_api_headers(r)
