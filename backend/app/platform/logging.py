"""Structured, ALLOW-LISTED logging (D10, NFR-PRIV-2, SEC-LOG-06).

The control is the allow-list: fields outside ``ALLOWED_FIELDS`` are dropped,
free-text messages and ``args`` are never emitted, and exceptions are reduced to
their class name. Nothing is regex-scrubbed because nothing unsafe is let through.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        "request_id",
        "route",
        "status",
        "duration_ms",
        "ua_family",
        "error_code",
        "error_class",
        # P1-T07 (worker, audit verify): job types match ^[a-z][a-z0-9_]{0,62}$ (DB CHECK)
        "job_type",
        "count",
    }
)

DEV_LINK_LOGGER = "app.email"
DEV_LINK_EVENT = "email.outbox_dev_link"

_EVENT_PATTERN = re.compile(r"[a-z0-9_.:-]{1,80}")
_MAX_VALUE_LEN = 200


def _clean_value(value: object) -> object:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int | float):
        return value
    text = str(value)[:_MAX_VALUE_LEN]
    # Escape control characters so a value can never forge a log line (SEC-LOG-04).
    return "".join(ch if ch.isprintable() else f"\\x{ord(ch):02x}" for ch in text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "event", None)
        if not isinstance(event, str):
            event = "unstructured"
        elif not _EVENT_PATTERN.fullmatch(event):
            event = "invalid_event"
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": event,
        }
        for name in ALLOWED_FIELDS:
            if name in record.__dict__:
                payload[name] = _clean_value(record.__dict__[name])
        # P1-T09 acceptance 4: the DEV-ONLY outbox link, accepted from exactly one logger and
        # event (app.email.outbox emits it only when APP_ENV=development).
        if (
            record.name == DEV_LINK_LOGGER
            and event == DEV_LINK_EVENT
            and "dev_link" in record.__dict__
        ):
            payload["dev_link"] = _clean_value(record.__dict__["dev_link"])
        if record.exc_info and record.exc_info[0] is not None and "error_class" not in payload:
            payload["error_class"] = record.exc_info[0].__name__
        # record.getMessage(), record.args, exc_text and stack_info are deliberately ignored.
        return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    *,
    exc: BaseException | None = None,
    **fields: object,
) -> None:
    """Emit one structured event. Non-allow-listed ``fields`` are dropped."""
    extra: dict[str, object] = {"event": event}
    for name, value in fields.items():
        if name in ALLOWED_FIELDS:
            extra[name] = value
    if exc is not None:
        extra["error_class"] = type(exc).__name__
    logger.log(level, event, extra=extra)


_UA_FAMILIES: tuple[tuple[str, str], ...] = (
    ("edg/", "edge"),
    ("firefox/", "firefox"),
    ("chrome/", "chrome"),
    ("safari/", "safari"),
    ("curl/", "curl"),
)


def ua_family(user_agent: str | None) -> str:
    """Coarse user-agent family; the raw string is never logged."""
    if not user_agent:
        return "none"
    lowered = user_agent.lower()
    for needle, family in _UA_FAMILIES:
        if needle in lowered:
            return family
    return "other"


def configure_logging(level: str = "INFO") -> None:
    """Install the JSON handler on the root logger once (idempotent)."""
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not any(getattr(h, "_oos_handler", False) for h in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler._oos_handler = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    # uvicorn installs its own plain-text handlers (which print exception messages and
    # tracebacks) before loading the app factory. Strip them so its records reach the
    # root JSON handler and are reduced to the allow-list like everything else.
    for name in ("uvicorn", "uvicorn.error"):
        uv_logger = logging.getLogger(name)
        uv_logger.handlers = []
        uv_logger.propagate = True
    # uvicorn's access log prints raw paths and query strings; our middleware logs instead.
    access = logging.getLogger("uvicorn.access")
    access.handlers = []
    access.propagate = False
    access.disabled = True
