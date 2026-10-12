"""API_SPEC 1.5 error format and code-to-status mapping."""

from __future__ import annotations

import pytest
from app.main import create_app
from app.platform import errors
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

MARKER = "SECRET-MARKER-9f3a"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=5)


def _app() -> FastAPI:
    app = create_app()

    @app.get("/t/boom")
    def boom() -> None:
        raise RuntimeError(f"db password is {MARKER}")

    @app.get("/t/app-error")
    def app_error() -> None:
        raise errors.AppError("CONFLICT")

    @app.get("/t/details")
    def details() -> None:
        raise errors.ValidationFailed(
            details=[errors.ErrorDetail(field="email", code="invalid_format", message="Invalid.")]
        )

    @app.post("/t/body")
    def body(payload: Body) -> dict[str, str]:
        return {"name": payload.name}

    @app.get("/t/item/{item_id}")
    def item(item_id: int) -> dict[int, int]:
        return {item_id: item_id}

    @app.get("/t/http/{status}")
    def http_error(status: int) -> None:
        raise HTTPException(status_code=status, detail=MARKER, headers=_HEADERS.get(status))

    return app


_HEADERS = {
    401: {"WWW-Authenticate": 'Cookie realm="app"'},
    429: {"Retry-After": "30"},
    503: {"Retry-After": "120"},
}


@pytest.fixture
def tclient() -> TestClient:
    return TestClient(_app(), raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("BAD_REQUEST", 400),
        ("UNAUTHENTICATED", 401),
        ("SESSION_EXPIRED", 401),
        ("REAUTH_REQUIRED", 401),
        ("INVALID_CREDENTIALS", 401),
        ("FORBIDDEN", 403),
        ("CSRF_FAILED", 403),
        ("EMAIL_NOT_VERIFIED", 403),
        ("POLICY_ACCEPTANCE_REQUIRED", 403),
        ("ACCOUNT_SUSPENDED", 403),
        ("NOT_FOUND", 404),
        ("CONFLICT", 409),
        ("VERSION_CONFLICT", 409),
        ("ALREADY_CONSUMED", 409),
        ("APPROVAL_INVALIDATED", 409),
        ("APPROVAL_EXPIRED", 410),
        ("PRECONDITION_FAILED", 412),
        ("UNSUPPORTED_MEDIA_TYPE", 415),
        ("VALIDATION_ERROR", 422),
        ("UNSUPPORTED_CLAIMS_UNRESOLVED", 422),
        ("APPROVAL_HASH_MISMATCH", 422),
        ("RATE_LIMITED", 429),
        ("INTERNAL_ERROR", 500),
        ("SERVICE_UNAVAILABLE", 503),
        ("SOURCE_DISABLED", 503),
    ],
)
def test_every_stable_code_maps_to_spec_status(code: str, status: int) -> None:
    assert errors.status_for(code) == status
    assert errors.AppError(code).status_code == status


def test_unknown_code_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown error code"):
        errors.AppError("MADE_UP")


def test_app_error_body_shape(tclient: TestClient) -> None:
    response = tclient.get("/t/app-error")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "CONFLICT"
    assert error["request_id"] == response.headers["X-Request-Id"]
    assert isinstance(error["message"], str)
    assert "details" not in error
    assert response.json().keys() == {"error"}


def test_details_included_when_present(tclient: TestClient) -> None:
    response = tclient.get("/t/details")
    assert response.status_code == 422
    assert response.json()["error"]["details"] == [
        {"field": "email", "code": "invalid_format", "message": "Invalid."}
    ]


def test_unknown_route_is_404_in_error_format(tclient: TestClient) -> None:
    response = tclient.get("/does/not/exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_unhandled_exception_is_generic_500_with_request_id_only(tclient: TestClient) -> None:
    response = tclient.get("/t/boom", headers={"X-Request-Id": "req-500-aaaa1111"})
    assert response.status_code == 500
    rid = response.headers["X-Request-Id"]  # untrusted client id replaced (RG2 M7)
    body = response.json()
    assert body == {
        "error": {
            "code": "INTERNAL_ERROR",
            "message": body["error"]["message"],
            "request_id": rid,
        }
    }
    assert MARKER not in response.text
    assert "RuntimeError" not in response.text
    assert "Traceback" not in response.text


def test_validation_error_does_not_echo_input(tclient: TestClient) -> None:
    response = tclient.post("/t/body", json={"name": "way-too-long-" + MARKER, "extra": MARKER})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert {d["field"] for d in error["details"]} >= {"name", "extra"}
    assert MARKER not in response.text


def test_path_param_validation_error_does_not_echo_input(tclient: TestClient) -> None:
    response = tclient.get("/t/item/" + MARKER)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert MARKER not in response.text


def test_malformed_json_is_400_bad_request(tclient: TestClient) -> None:
    response = tclient.post(
        "/t/body", content='{"name": ' + MARKER, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "BAD_REQUEST"
    assert MARKER not in response.text


def test_method_not_allowed_uses_error_format(tclient: TestClient) -> None:
    response = tclient.post("/healthz")
    assert response.status_code == 405
    assert response.json()["error"]["request_id"] == response.headers["X-Request-Id"]


def test_method_not_allowed_keeps_405_code_and_allow_header(tclient: TestClient) -> None:
    response = tclient.post("/healthz")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert "GET" in response.headers["Allow"]


@pytest.mark.parametrize(
    ("status", "code", "header"),
    [
        (401, "UNAUTHENTICATED", "WWW-Authenticate"),
        (429, "RATE_LIMITED", "Retry-After"),
        (503, "SERVICE_UNAVAILABLE", "Retry-After"),
    ],
)
def test_http_exception_status_code_and_headers_pass_through(
    tclient: TestClient, status: int, code: str, header: str
) -> None:
    response = tclient.get(f"/t/http/{status}")
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.headers[header] == _HEADERS[status][header]
    assert MARKER not in response.text


@pytest.mark.parametrize(
    ("status", "code"),
    [(400, "BAD_REQUEST"), (403, "FORBIDDEN"), (404, "NOT_FOUND"), (409, "CONFLICT")],
)
def test_mapped_4xx_keep_status_and_code(tclient: TestClient, status: int, code: str) -> None:
    response = tclient.get(f"/t/http/{status}")
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize("status", [402, 418, 451])
def test_unmapped_4xx_keep_status_with_bad_request_code(tclient: TestClient, status: int) -> None:
    response = tclient.get(f"/t/http/{status}")
    assert response.status_code == status
    assert response.json()["error"]["code"] == "BAD_REQUEST"
    assert MARKER not in response.text


@pytest.mark.parametrize("status", [500, 502, 504])
def test_other_5xx_become_internal_error(tclient: TestClient, status: int) -> None:
    response = tclient.get(f"/t/http/{status}")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert MARKER not in response.text


def test_validation_field_with_pii_key_is_replaced_by_body(tclient: TestClient) -> None:
    pii_key = "victim.marker@example.invalid"
    response = tclient.post("/t/body", json={"name": "ok", pii_key: "x"})
    assert response.status_code == 422
    fields = {d["field"] for d in response.json()["error"]["details"]}
    assert "body" in fields
    assert pii_key not in response.text
    assert "victim" not in response.text


@pytest.mark.parametrize(
    "key", ["has space MARKERX", "new\nline", 'quote"MARKERX', "<script>", "ünïcode"]
)
def test_validation_field_outside_safe_charset_is_body(tclient: TestClient, key: str) -> None:
    response = tclient.post("/t/body", json={"name": "ok", key: "x"})
    assert response.status_code == 422
    fields = [d["field"] for d in response.json()["error"]["details"]]
    assert fields == ["body"]


def test_validation_field_is_truncated_to_64_chars(tclient: TestClient) -> None:
    long_key = "k" * 200
    response = tclient.post("/t/body", json={"name": "ok", long_key: "x"})
    assert response.status_code == 422
    (detail,) = response.json()["error"]["details"]
    assert detail["field"] == "k" * 64


def test_validation_field_keeps_safe_dotted_path(tclient: TestClient) -> None:
    response = tclient.post("/t/body", json={"name": "way-too-long"})
    assert response.json()["error"]["details"][0]["field"] == "name"
