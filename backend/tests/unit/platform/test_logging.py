"""NFR-PRIV-2 / SEC-LOG-06: allow-listed structured logging (D10)."""

from __future__ import annotations

import io
import json
import logging

import pytest
from app.platform import logging as plog
from app.platform.logging import ALLOWED_FIELDS, JsonFormatter, log_event
from fastapi.testclient import TestClient

MARKERS = {
    "email": "victim.marker@example.invalid",
    "token": "tok_MARKER_0123456789abcdef",
    "password": "P@ssw0rd-MARKER-xyz",
    "cookie": "__Host-session=MARKERCOOKIE123",
    "body": "my resume says MARKERBODYTEXT",
}


@pytest.fixture
def stream() -> io.StringIO:
    return io.StringIO()


@pytest.fixture
def logger(stream: io.StringIO) -> logging.Logger:
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    lg = logging.getLogger("app.test.allowlist")
    lg.handlers = [handler]
    lg.propagate = False
    lg.setLevel(logging.DEBUG)
    return lg


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def test_allowed_fields_are_exactly_the_documented_set() -> None:
    assert (
        frozenset(
            {
                "request_id",
                "route",
                "status",
                "duration_ms",
                "ua_family",
                "error_code",
                "error_class",
                # P1-T07 worker/audit events: a fixed job-type code and a count, nothing personal
                "job_type",
                "count",
            }
        )
        == ALLOWED_FIELDS
    )


def test_allowed_fields_are_emitted(logger: logging.Logger, stream: io.StringIO) -> None:
    log_event(
        logger,
        logging.INFO,
        "http.request",
        request_id="rid-1",
        route="/api/v1/x/{id}",
        status=200,
        duration_ms=1.5,
        ua_family="curl",
        error_code="NOT_FOUND",
    )
    (line,) = _lines(stream)
    assert line["event"] == "http.request"
    assert line["request_id"] == "rid-1"
    assert line["route"] == "/api/v1/x/{id}"
    assert line["status"] == 200
    assert line["duration_ms"] == 1.5
    assert line["ua_family"] == "curl"
    assert line["error_code"] == "NOT_FOUND"
    assert {"ts", "level", "logger"} <= line.keys()


def test_pii_markers_as_extra_fields_are_dropped_not_scrubbed(
    logger: logging.Logger, stream: io.StringIO
) -> None:
    log_event(logger, logging.INFO, "http.request", request_id="rid-2", **MARKERS)
    logger.info("hello", extra={**MARKERS, "event": "x.y"})
    raw = stream.getvalue()
    for marker in MARKERS.values():
        assert marker not in raw
    for name in MARKERS:
        assert f'"{name}"' not in raw
    assert json.loads(raw.splitlines()[0])["request_id"] == "rid-2"


def test_free_text_message_and_args_never_emitted(
    logger: logging.Logger, stream: io.StringIO
) -> None:
    logger.warning("user %s logged in with %s", MARKERS["email"], MARKERS["password"])
    logger.info(f"raw fstring {MARKERS['token']}")
    raw = stream.getvalue()
    for marker in MARKERS.values():
        assert marker not in raw
    assert len(_lines(stream)) == 2


def test_exception_is_class_and_code_only(logger: logging.Logger, stream: io.StringIO) -> None:
    try:
        raise ValueError(f"bad value {MARKERS['email']} {MARKERS['body']}")
    except ValueError:
        logger.exception("failed")
    raw = stream.getvalue()
    (line,) = _lines(stream)
    assert line["error_class"] == "ValueError"
    assert "Traceback" not in raw
    assert "exc_info" not in raw
    for marker in MARKERS.values():
        assert marker not in raw


def test_log_event_with_exc_uses_class_and_code(
    logger: logging.Logger, stream: io.StringIO
) -> None:
    exc = KeyError(MARKERS["token"])
    log_event(logger, logging.ERROR, "unhandled", exc=exc, error_code="INTERNAL_ERROR")
    (line,) = _lines(stream)
    assert line["error_class"] == "KeyError"
    assert line["error_code"] == "INTERNAL_ERROR"
    assert MARKERS["token"] not in stream.getvalue()


def test_control_characters_in_allowed_values_are_escaped(
    logger: logging.Logger, stream: io.StringIO
) -> None:
    log_event(logger, logging.INFO, "http.request", route="/a\nFAKE LOG LINE\r{x}")
    assert len(stream.getvalue().splitlines()) == 1
    (line,) = _lines(stream)
    assert "\n" not in str(line["route"])
    assert "\r" not in str(line["route"])


def test_invalid_event_name_is_replaced(logger: logging.Logger, stream: io.StringIO) -> None:
    log_event(logger, logging.INFO, f"user {MARKERS['email']} signed in")
    (line,) = _lines(stream)
    assert line["event"] == "invalid_event"
    assert MARKERS["email"] not in stream.getvalue()


def test_request_with_pii_in_headers_query_and_body_never_reaches_logs(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    formatter = JsonFormatter()
    with caplog.at_level(logging.DEBUG):
        client.post(
            f"/api/v1/meta/features?email={MARKERS['email']}",
            content=MARKERS["body"],
            headers={
                "Authorization": f"Bearer {MARKERS['token']}",
                "Cookie": MARKERS["cookie"],
                "X-CSRF-Token": MARKERS["token"],
                "User-Agent": f"Mozilla/5.0 Firefox/130 {MARKERS['email']}",
            },
        )
        client.get(f"/missing/{MARKERS['email']}", headers={"Cookie": MARKERS["cookie"]})
    rendered = "\n".join(formatter.format(r) for r in caplog.records)
    assert rendered
    for marker in MARKERS.values():
        assert marker not in rendered


def test_access_log_records_route_template_and_ua_family(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        client.get("/healthz", headers={"User-Agent": "Mozilla/5.0 Firefox/130.0"})
    records = [r for r in caplog.records if getattr(r, "event", "") == "http.request"]
    assert records
    rendered = json.loads(JsonFormatter().format(records[-1]))
    assert rendered["route"] == "/healthz"
    assert rendered["status"] == 200
    assert rendered["ua_family"] == "firefox"
    assert isinstance(rendered["duration_ms"], int | float)
    assert rendered["request_id"]


def test_unmatched_route_is_not_logged_with_raw_path(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        client.get(f"/secret/{MARKERS['token']}")
    rendered = "\n".join(JsonFormatter().format(r) for r in caplog.records)
    assert MARKERS["token"] not in rendered


@pytest.mark.parametrize(
    ("ua", "family"),
    [
        ("Mozilla/5.0 (X11; Linux) Chrome/120 Safari/537", "chrome"),
        ("Mozilla/5.0 Edg/120 Chrome/120", "edge"),
        ("Mozilla/5.0 Firefox/130.0", "firefox"),
        ("Mozilla/5.0 Version/17 Safari/605", "safari"),
        ("curl/8.5.0", "curl"),
        ("totally-custom-agent/1.0 victim@example.invalid", "other"),
        ("", "none"),
    ],
)
def test_ua_family_is_coarse(ua: str, family: str) -> None:
    assert plog.ua_family(ua) == family


def test_configure_logging_is_idempotent() -> None:
    plog.configure_logging("INFO")
    plog.configure_logging("INFO")
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_oos_handler", False)]
    assert len(ours) == 1


@pytest.fixture
def uvicorn_configured() -> None:
    """Apply uvicorn's own dictConfig first, as ``uvicorn app.main:create_app`` does."""
    import logging.config

    from uvicorn.config import LOGGING_CONFIG

    logging.config.dictConfig(LOGGING_CONFIG)


@pytest.mark.usefixtures("uvicorn_configured")
@pytest.mark.parametrize("name", ["uvicorn", "uvicorn.error"])
def test_uvicorn_loggers_route_through_json_handler(name: str) -> None:
    from app.main import create_app

    create_app()
    lg = logging.getLogger(name)
    assert lg.handlers == []
    assert lg.propagate is True
    access = logging.getLogger("uvicorn.access")
    assert access.disabled is True
    assert access.handlers == []


@pytest.mark.usefixtures("uvicorn_configured")
def test_uvicorn_error_exception_is_logged_as_class_only() -> None:
    from app.main import create_app

    create_app()
    (handler,) = [h for h in logging.getLogger().handlers if getattr(h, "_oos_handler", False)]
    assert isinstance(handler, logging.StreamHandler)
    buffer = io.StringIO()
    previous = handler.setStream(buffer)
    try:
        try:
            raise ValueError(f"boom {MARKERS['email']} {MARKERS['token']}")
        except ValueError:
            logging.getLogger("uvicorn.error").exception(
                "Exception in ASGI application %s", MARKERS["body"]
            )
    finally:
        handler.setStream(previous)
    raw = buffer.getvalue()
    lines = [json.loads(line) for line in raw.splitlines() if line]
    assert lines
    assert lines[-1]["error_class"] == "ValueError"
    assert lines[-1]["logger"] == "uvicorn.error"
    assert "Traceback" not in raw
    assert "boom" not in raw
    assert "Exception in ASGI" not in raw
    for marker in MARKERS.values():
        assert marker not in raw
