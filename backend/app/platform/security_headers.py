"""API security headers on every HTTP response (P1-T26; NFR-SEC-4, API_SPEC 1.9, SECURITY.md 7).

Pure ASGI and installed OUTSIDE ``RequestContextMiddleware``, so the headers also reach error
envelopes, unmatched routes (404/405), validation errors and the last-resort 500.

- ``X-Content-Type-Options: nosniff``, ``X-Frame-Options: DENY`` and the JSON lock-down CSP
  ``default-src 'none'; frame-ancestors 'none'`` are forced (the API never serves a document).
- ``Cache-Control: no-store`` and ``Referrer-Policy: no-referrer`` are defaults: a route that
  sets its own value keeps it (API_SPEC 1.9 requires no-store on authenticated and auth
  responses; the default makes every other response no-store as well).
- ``Strict-Transport-Security`` only in deployed environments (TLS at the edge); on local plain
  HTTP it is meaningless. The edge (Vercel template, P1-T29) sets it for the SPA.
- Local-only interactive docs (``/docs``, ``/redoc``; not mounted in staging/production) load
  Swagger/ReDoc assets, so the JSON CSP is not applied to those two paths.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

API_CSP: Final = "default-src 'none'; frame-ancestors 'none'"
HSTS_VALUE: Final = "max-age=63072000; includeSubDomains"

_FORCED: Final = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
)
_DEFAULTS: Final = (
    ("Cache-Control", "no-store"),
    ("Referrer-Policy", "no-referrer"),
)


class SecurityHeadersMiddleware:
    def __init__(
        self, app: ASGIApp, *, hsts: bool = False, csp_exempt_paths: Iterable[str] = ()
    ) -> None:
        self.app = app
        self._hsts = hsts
        self._csp_exempt = frozenset(csp_exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        apply_csp = scope.get("path", "") not in self._csp_exempt

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _FORCED:
                    headers[name] = value
                if apply_csp:
                    headers["Content-Security-Policy"] = API_CSP
                for name, value in _DEFAULTS:
                    if name not in headers:
                        headers[name] = value
                if self._hsts:
                    headers["Strict-Transport-Security"] = HSTS_VALUE
            await send(message)

        await self.app(scope, receive, send_wrapper)
