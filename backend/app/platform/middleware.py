"""Pure-ASGI request context middleware: request id, access log, last-resort 500."""

from __future__ import annotations

import logging

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.platform import context
from app.platform.clock import Clock, SystemClock
from app.platform.errors import error_response
from app.platform.ids import is_safe_request_id, new_ulid
from app.platform.logging import log_event, ua_family

logger = logging.getLogger("app.http")

UNMATCHED_ROUTE = "unmatched"


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, clock: Clock | None = None) -> None:
        self.app = app
        self.clock = clock or SystemClock()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        # TODO(P1-T10): trust an incoming X-Request-Id only on requests the edge has
        # authenticated (X-Edge-Auth). Until then any client-supplied id passing
        # is_safe_request_id() is echoed and logged as-is (format-checked, not trusted).
        incoming = headers.get("x-request-id", "")
        request_id = incoming if is_safe_request_id(incoming) else new_ulid(self.clock)
        token = context.set_request_id(request_id)
        started = self.clock.monotonic()
        status_holder = {"status": 0}
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_holder["status"] = message["status"]
                MutableHeaders(scope=message)["X-Request-Id"] = request_id
            await send(message)

        error: BaseException | None = None
        try:
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception as exc:
                error = exc
                if response_started:
                    raise
                response = error_response("INTERNAL_ERROR", request_id)
                status_holder["status"] = response.status_code
                await response(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            template = getattr(route, "path", None) or UNMATCHED_ROUTE
            log_event(
                logger,
                logging.ERROR if error else logging.INFO,
                "http.request",
                exc=error,
                request_id=request_id,
                route=template,
                status=status_holder["status"],
                duration_ms=round((self.clock.monotonic() - started) * 1000, 2),
                ua_family=ua_family(headers.get("user-agent")),
                error_code="INTERNAL_ERROR" if error else None,
            )
            context.reset_request_id(token)
