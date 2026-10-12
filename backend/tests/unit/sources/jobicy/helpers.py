"""Fixture plumbing: synthetic Jobicy responses served through the real SafeHttpClient."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
from app.sources.safe_http import SafeHttpClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "jobicy"
PUBLIC_IP = "93.184.215.14"


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


def items(name: str) -> list[Any]:
    jobs: list[Any] = load(name)["body"]["jobs"]
    return jobs


def as_response(fixture: dict[str, Any]) -> httpx.Response:
    body = json.dumps(fixture["body"]).encode("utf-8")
    return httpx.Response(
        fixture["status"], headers=fixture["headers"], stream=httpx.ByteStream(body)
    )


class ScriptedJobicy:
    """Serves fixtures in order (by file name or raw httpx.Response) and records requests."""

    def __init__(self, script: Sequence[str | httpx.Response]) -> None:
        self.script = list(script)
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.script:
            raise AssertionError(f"unexpected extra request: {request.url}")
        step = self.script.pop(0)
        return step if isinstance(step, httpx.Response) else as_response(load(step))

    def client(self) -> SafeHttpClient:
        return SafeHttpClient(
            ["jobicy.com"],
            resolver=lambda host, port: [PUBLIC_IP],
            transport=httpx.MockTransport(self.handler),
        )
