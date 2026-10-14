"""Route-wide log scrub (SEC-LOG-06, SEC-LOG-01/02; NFR-PRIV-2.1; SECURITY 14).

Every route of the app is driven on a migrated scratch database with realistic payloads that
carry unique markers: the email, every password (login, wrong login, change, reset), the
verify/reset/deletion-status tokens, the invite code, every session cookie value and CSRF token,
profile free text and the job-report note. Failure paths with markers (422, 401, 404, a
forced 500 whose exception message holds markers) and the worker delivering the mails run too.
Logging is at DEBUG for the whole run.

Captured: every app log handler's output (the JSON handler's stream is redirected into the
capture buffer for the run), an extra root handler with the app's ``JsonFormatter`` (so a
record is captured even if no handler is installed), and the process stdout/stderr (capfd).
No marker may appear in any of them.

Negative controls (``test_capture_detects_*``): a marker logged through an allow-listed field
and a marker printed to stdout/stderr ARE detected by the same capture, proving it is live; a
marker in a non-allow-listed field, a free-text message, ``args`` and an exception message is
NOT emitted (the allow-list, not the capture, is what keeps it out).
"""

from __future__ import annotations

import base64
import io
import logging
import uuid
from pathlib import Path
from typing import Any

import pytest
from app.email.outbox import OutboxSender
from app.platform.logging import JsonFormatter, log_event
from app.platform.policies import FRAMEWORK_PUBLIC_PATHS, Policy, iter_routes, policy
from app.worker.handlers import build_handlers
from app.worker.loop import Worker
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from httpx import Response

from tests.integration.identity.conftest import ORIGIN, IdentityEnv, headers, ienv
from tests.integration.ingest.conftest import _no_network
from tests.integration.ingest.helpers import TWO_PAGES, FakeClock, Scripted, enable_jobicy, ingestor

__all__ = ["_no_network", "ienv"]

pytestmark = pytest.mark.sec("SEC-LOG-06")

SAME = {"sec-fetch-site": "same-origin"}


class LogCapture:
    """Redirects every app stream handler into one buffer and adds a JsonFormatter handler."""

    def __init__(self) -> None:
        self.buffer = io.StringIO()
        self._swapped: list[tuple[logging.StreamHandler[Any], Any]] = []
        self._handler = logging.StreamHandler(self.buffer)
        self._handler.setFormatter(JsonFormatter())
        self._handler.setLevel(logging.DEBUG)
        self._root_level = logging.NOTSET

    @staticmethod
    def _all_loggers() -> list[logging.Logger]:
        found = [logging.getLogger()]
        for item in logging.Logger.manager.loggerDict.values():
            if isinstance(item, logging.Logger):
                found.append(item)
        return found

    def __enter__(self) -> LogCapture:
        root = logging.getLogger()
        self._root_level = root.level
        root.setLevel(logging.DEBUG)
        for lg in self._all_loggers():
            for h in lg.handlers:
                # pytest's own report handlers are not application output.
                if type(h).__module__.startswith("_pytest"):
                    continue
                if isinstance(h, logging.StreamHandler) and h is not self._handler:
                    # Direct swap (no flush of the old stream, which may be a closed capture).
                    self._swapped.append((h, h.stream))
                    h.stream = self.buffer
        root.addHandler(self._handler)
        return self

    def __exit__(self, *exc: object) -> None:
        root = logging.getLogger()
        root.removeHandler(self._handler)
        for h, old in self._swapped:
            h.stream = old
        root.setLevel(self._root_level)

    @property
    def text(self) -> str:
        return self.buffer.getvalue()

    def last_route(self) -> str | None:
        import json

        for line in reversed(self.text.splitlines()):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("event") == "http.request":
                return str(record.get("route"))
        return None


def token_forms(token: str) -> list[str]:
    """The raw token and its decoded byte forms (hex, standard base64)."""
    forms = [token]
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except ValueError:
        return forms
    if raw:
        forms += [raw.hex(), base64.b64encode(raw).decode()]
    return forms


def _hits(haystacks: dict[str, str], markers: dict[str, str]) -> list[str]:
    return [
        f"{label} in {where}"
        for label, marker in markers.items()
        for where, hay in haystacks.items()
        if marker and marker in hay
    ]


# --- Negative controls (no database) -------------------------------------------------------------


def test_capture_detects_an_allow_listed_marker_and_stdio(
    capfd: pytest.CaptureFixture[str],
) -> None:
    marker = f"NEGCTL{uuid.uuid4().hex}"
    with LogCapture() as cap:
        log_event(logging.getLogger("app.http"), logging.INFO, "test.marker", route=marker)
        print(f"stdout {marker}-out")  # noqa: T201
        import sys

        sys.stderr.write(f"stderr {marker}-err\n")
    out = capfd.readouterr()
    assert marker in cap.text  # the capture sees log output
    assert f"{marker}-out" in out.out  # and stdout
    assert f"{marker}-err" in out.err  # and stderr
    assert _hits({"logs": cap.text}, {"m": marker}) == ["m in logs"]


def test_capture_detects_but_allow_list_drops_non_allow_listed_content(
    capfd: pytest.CaptureFixture[str],
) -> None:
    run = uuid.uuid4().hex
    m_field, m_msg, m_arg, m_exc = (f"{k}{run}" for k in ("FIELD", "MSG", "ARG", "EXC"))
    with LogCapture() as cap:
        lg = logging.getLogger("app.anything")
        lg.info("free text", extra={"event": "x.y", "email": m_field, "route": "kept"})
        lg.warning(f"message {m_msg} %s", m_arg)
        try:
            raise RuntimeError(m_exc)
        except RuntimeError:
            lg.exception("boom")
        log_event(lg, logging.INFO, "x.z", password=m_field, token=m_field)
    out = capfd.readouterr()
    assert '"route":"kept"' in cap.text  # the records were captured...
    assert '"error_class":"RuntimeError"' in cap.text
    blob = cap.text + out.out + out.err
    for marker in (m_field, m_msg, m_arg, m_exc):  # ...but nothing outside the allow-list
        assert marker not in blob


# --- Route-wide scrub (database) -----------------------------------------------------------------


class Driver:
    def __init__(self, client: TestClient, cap: LogCapture) -> None:
        self.client = client
        self.cap = cap
        self.covered: set[tuple[str, str]] = set()
        self.markers: dict[str, str] = {}
        self.csrf: str = ""

    def call(self, method: str, url: str, expect: int | None = None, **kw: Any) -> Response:
        r: Response = self.client.request(method, url, **kw)
        route = self.cap.last_route()
        assert route is not None
        self.covered.add((method, route))
        if expect is not None:
            assert r.status_code == expect, (method, url, r.status_code, r.text)
        self.note_session()
        return r

    def note_session(self) -> None:
        cookie = self.client.cookies.get("__Host-session")
        if cookie:
            for i, form in enumerate(token_forms(cookie)):
                self.markers[f"session_cookie[{cookie[:4]}].{i}"] = form

    def mark(self, label: str, value: str, *, token: bool = False) -> None:
        if token:
            for i, form in enumerate(token_forms(value)):
                self.markers[f"{label}.{i}"] = form
        else:
            self.markers[label] = value

    def h(self, **extra: str) -> dict[str, str]:
        out = headers(self.csrf or None)
        out.update(extra)
        return out

    def login(self, email: str, password: str) -> None:
        r = self.call(
            "POST",
            "/api/v1/auth/login",
            200,
            json={"email": email, "password": password},
            headers=headers(),
        )
        self.csrf = str(r.json()["csrf_token"])
        self.mark(f"csrf[{self.csrf[:4]}]", self.csrf)

    def refresh_csrf(self) -> None:
        r = self.call("GET", "/api/v1/auth/session", 200)
        self.csrf = str(r.json()["csrf_token"])
        self.mark(f"csrf[{self.csrf[:4]}]", self.csrf)


_FACTS: dict[str, tuple[dict[str, object], str]] = {
    "skills": ({"name": "Skill {m}", "level": "lvl {m}"}, "name"),
    "experiences": (
        {
            "title": "Title {m}",
            "company": "Company {m}",
            "start_date": "2020-01-01",
            "description": "I did things {m}\nand more {m}",
        },
        "title",
    ),
    "educations": ({"institution": "Uni {m}", "field": "Field {m}"}, "institution"),
    "projects": (
        {"name": "Project {m}", "description": "Desc {m}", "url": "https://example.test/{m}"},
        "name",
    ),
    "credentials": ({"name": "Cert {m}", "issuer": "Issuer {m}"}, "name"),
    "links": ({"label": "Link {m}", "url": "https://example.test/l/{m}"}, "label"),
}


def _fill(template: dict[str, object], m: str) -> dict[str, object]:
    return {k: v.format(m=m) if isinstance(v, str) else v for k, v in template.items()}


def _drive_everything(ienv: IdentityEnv, d: Driver, run: str, tmp_path: Path) -> None:
    email = f"scrub.{run}@example.test"
    pw1, pw_wrong = f"first {run} horse battery", f"wrong {run} horse battery"
    pw2, pw3 = f"second {run} staple lamp", f"third {run} river stone"
    profile, note, search = f"PROFILE{run}", f"NOTE{run}", f"SEARCH{run}"
    for label, value in (
        ("email", email),
        ("email_local", f"scrub.{run}"),
        ("password1", pw1),
        ("password_wrong", pw_wrong),
        ("password2", pw2),
        ("password3", pw3),
        ("profile_text", profile),
        ("report_note", note),
        ("search", search),
    ):
        d.mark(label, value)

    # framework + public reads
    for path in sorted(FRAMEWORK_PUBLIC_PATHS):
        # Starlette routes do not set scope["route"], so the access log says "unmatched";
        # coverage is recorded from the 200 instead.
        d.call("GET", path, 200)
        d.covered.add(("GET", path))
    d.call("GET", "/healthz", 200)
    d.call("GET", "/readyz")
    d.call("GET", "/api/v1/meta/features", 200)
    d.call("GET", "/api/v1/policies/current", 200)
    d.call("GET", "/api/v1/policies/terms/1", 200)
    d.call("GET", f"/api/v1/policies/{profile}/1")

    # registration (+ a 422 carrying the markers)
    invite = ienv.invite()
    d.mark("invite_code", invite, token=True)
    d.call(
        "POST",
        "/api/v1/auth/register",
        422,
        json={
            "email": f"scrub.{run}\u0007@example.test",
            "password": pw1,
            "terms_version": "1",
            "privacy_version": "1",
            "invite_code": invite,
        },
        headers=headers(),
    )
    d.call(
        "POST",
        "/api/v1/auth/register",
        202,
        json={
            "email": email,
            "password": pw1,
            "terms_version": "1",
            "privacy_version": "1",
            "invite_code": invite,
        },
        headers=headers(),
    )
    verify = ienv.token_from_job_template("verify_email")
    d.mark("verify_token", verify, token=True)
    d.call("POST", "/api/v1/auth/verify-email", 204, json={"token": verify}, headers=headers())
    d.call("POST", "/api/v1/auth/verify-email", 400, json={"token": verify}, headers=headers())
    d.call(
        "POST", "/api/v1/auth/resend-verification", 202, json={"email": email}, headers=headers()
    )

    # login: wrong password (401), then right
    d.call(
        "POST",
        "/api/v1/auth/login",
        401,
        json={"email": email, "password": pw_wrong},
        headers=headers(),
    )
    d.login(email, pw1)
    d.refresh_csrf()
    d.call(
        "POST",
        "/api/v1/me/policy-acceptances",
        204,
        json={"terms_version": "1", "privacy_version": "1"},
        headers=d.h(),
    )
    d.call("GET", "/api/v1/me/policy-acceptances", 200)

    # profile
    d.call("GET", "/api/v1/me/profile", 200)
    d.call(
        "PATCH",
        "/api/v1/me/profile",
        200,
        json={"display_name": f"Name {profile}", "headline": f"Headline {profile}"},
        headers=d.h(),
    )
    d.call(
        "PATCH", "/api/v1/me/profile", 422, json={"headline": f"bad\u0000{profile}"}, headers=d.h()
    )
    for collection, (template, key) in _FACTS.items():
        base = f"/api/v1/me/profile/{collection}"
        created = d.call("POST", base, 201, json=_fill(template, profile), headers=d.h())
        fact = created.json()["id"]
        d.call("GET", base, 200)
        d.call("PATCH", f"{base}/{fact}", 200, json={key: f"Changed {profile}"}, headers=d.h())
        d.call("PATCH", f"{base}/{profile}", 422, json={key: profile}, headers=d.h())
        d.call("DELETE", f"{base}/{fact}", 204, headers=d.h())

    # jobs
    enable_jobicy(ienv.db)
    from datetime import UTC, datetime

    ingestor(ienv.db, Scripted(TWO_PAGES), FakeClock(datetime.now(UTC))).run_due()
    job = str(ienv.db.run("postgres", "SELECT id FROM public.jobs ORDER BY id LIMIT 1")[0][0])
    d.call("GET", "/api/v1/jobs", 200, params={"q": search, "company": search})
    d.call("GET", "/api/v1/jobs?limit=2", 200)
    d.call("GET", f"/api/v1/jobs/{job}", 200)
    d.call("GET", f"/api/v1/jobs/{search}", 422)
    d.call("GET", f"/api/v1/jobs/{job}/match", 200)
    d.call(
        "PUT",
        f"/api/v1/jobs/{job}/state",
        204,
        json={"saved": True, "dismissed": False},
        headers=d.h(),
    )
    d.call(
        "POST",
        f"/api/v1/jobs/{job}/reports",
        201,
        json={"reason": "other", "note": f"This listing {note}\nis odd {note}"},
        headers=d.h(),
    )
    d.call(
        "POST",
        f"/api/v1/jobs/{job}/reports",
        422,
        json={"reason": "other", "note": f"x\u0000{note}"},
        headers=d.h(),
    )

    # reauth (wrong, right), password change (rotates the session), export
    d.call("POST", "/api/v1/auth/reauth", 401, json={"password": pw_wrong}, headers=d.h())
    d.call("POST", "/api/v1/auth/reauth", 204, json={"password": pw1}, headers=d.h())
    d.call("POST", "/api/v1/me/password", 204, json={"new_password": pw2}, headers=d.h())
    d.refresh_csrf()
    d.call("POST", "/api/v1/auth/reauth", 204, json={"password": pw2}, headers=d.h())
    d.call("GET", "/api/v1/me/export", 200, headers=SAME)
    d.call("POST", "/api/v1/auth/logout", 204, headers=d.h())
    d.csrf = ""

    # forgot + reset (wrong token, then the real one); the worker delivers the reset mail
    d.call("POST", "/api/v1/auth/password/forgot", 202, json={"email": email}, headers=headers())
    reset = ienv.token_from_job_template("reset_password")
    d.mark("reset_token", reset, token=True)
    outbox = OutboxSender("test")
    worker = Worker(
        ienv.db.factory("app_worker"),
        build_handlers(
            private_key=ienv.private_key,
            sender=outbox,
            base_url="https://app.test",
            ledger_path=tmp_path / "ledger.jsonl",
        ),
        maintenance_interval=None,
    )
    worker.run_once()
    d.call(
        "POST",
        "/api/v1/auth/password/reset",
        400,
        json={"token": verify, "new_password": pw3},
        headers=headers(),
    )
    d.call(
        "POST",
        "/api/v1/auth/password/reset",
        204,
        json={"token": reset, "new_password": pw3},
        headers=headers(),
    )

    # deletion + deletion status
    d.login(email, pw3)
    d.call("POST", "/api/v1/auth/reauth", 204, json={"password": pw3}, headers=d.h())
    d.call("POST", "/api/v1/me/deletion", 202, json={"confirm": "DELETE"}, headers=d.h())
    status_token = ienv.token_from_job_template("deletion_status")
    d.mark("deletion_status_token", status_token, token=True)
    d.call(
        "POST", "/api/v1/me/deletion-status", 200, json={"token": status_token}, headers=headers()
    )
    d.call("POST", "/api/v1/me/deletion-status", 404, json={"token": reset}, headers=headers())
    # a stale cookie and a forged CSRF token on an authenticated route
    d.call("GET", "/api/v1/auth/session", 401)

    # unmatched paths and queries carrying markers
    d.call("GET", f"/api/v1/nope/{profile}?email={email}&token={reset}")

    # forced 500 whose exception message carries markers (test-only route)
    d.call(
        "POST",
        "/api/v1/test-only/boom",
        500,
        json={"email": email, "password": pw1},
        headers=headers(),
    )

    # the worker delivers the deletion-status mail (link carries the status token)
    worker.run_once()
    links = [m.link or "" for m in outbox.messages]
    assert any(reset in link for link in links)
    assert any(status_token in link for link in links)


@pytest.mark.db
def test_no_marker_reaches_any_log_across_every_route(
    ienv: IdentityEnv, capfd: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    run = uuid.uuid4().hex[:12]

    def boom() -> None:
        raise RuntimeError(f"boom scrub.{run}@example.test first {run} horse battery")

    ienv.app.add_api_route(
        "/api/v1/test-only/boom", boom, methods=["POST"], dependencies=[policy(Policy.PUBLIC)]
    )
    capfd.readouterr()  # discard fixture set-up output
    with LogCapture() as cap, ienv.client() as client:
        d = Driver(client, cap)
        _drive_everything(ienv, d, run, tmp_path)
        # in-run positive control: the capture is still attached at the end of the run
        sentinel = f"SENTINEL{run}"
        log_event(logging.getLogger("app.http"), logging.INFO, "test.sentinel", route=sentinel)
    out = capfd.readouterr()
    assert sentinel in cap.text

    # Coverage: every API route and framework route was driven at least once.
    expected: set[tuple[str, str]] = set()
    for route in iter_routes(ienv.app):
        if isinstance(route.original_route, APIRoute):
            expected |= {(m, str(route.path)) for m in route.methods or ()}
        else:
            expected.add(("GET", str(route.path)))

    # The access log's ``route`` is the router-relative template (no ``/api/v1`` prefix;
    # reported RG5 finding), so a prefixed route counts as covered by its relative template.
    def covered(method: str, path: str) -> bool:
        relative = path.removeprefix("/api/v1") if path.startswith("/api/v1/") else path
        return (method, path) in d.covered or (method, relative) in d.covered

    missing = sorted(key for key in expected if not covered(*key))
    assert missing == []

    # Sanity: the run produced real request logs at DEBUG.
    assert cap.text.count('"event":"http.request"') >= len(expected)
    assert len(d.markers) >= 25
    hits = _hits({"logs": cap.text, "stdout": out.out, "stderr": out.err}, d.markers)
    assert hits == []
    # The forced 500 was logged with its class only.
    assert '"error_class":"RuntimeError"' in cap.text
    assert ORIGIN not in cap.text
