"""Identity integration fixtures: a real app on a migrated scratch DB with an installed K_gate."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pytest
from app.cli import create_invite
from app.email.seal import generate_keypair, open_sealed
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text

from tests.conftest import strong_secret
from tests.integration.conftest import Db

ORIGIN = "http://localhost:5173"
PASSWORD = "correct horse battery 7"


@dataclass
class IdentityEnv:
    db: Db
    app: FastAPI
    key_spec: str
    public_key: str
    private_key: str
    pepper: str
    csrf_secret: str

    def client(self) -> TestClient:
        return TestClient(self.app, base_url="https://testserver", raise_server_exceptions=False)

    def invite(self, email: str | None = None) -> str:
        engine = create_engine(self.db.url("app_migrator"), poolclass=pool.NullPool)
        try:
            return create_invite(engine, email=email, days=7, pepper=self.pepper)
        finally:
            engine.dispose()

    def latest_job(self) -> tuple[uuid.UUID, str, dict[str, object], bytes | None]:
        rows = self.db.run(
            "app_worker",
            "SELECT id, type, payload, sealed_secret FROM public.background_jobs "
            "ORDER BY created_at DESC LIMIT 1",
        )
        r = rows[0]
        return r[0], r[1], r[2], None if r[3] is None else bytes(r[3])

    def token_from_job_template(self, template: str) -> str:
        """Token of the newest ``send_email`` job with this template (P1-T21)."""
        rows = self.db.run(
            "app_worker",
            "SELECT id, payload, sealed_secret FROM public.background_jobs "
            "WHERE type = 'send_email' AND payload->>'template' = :t "
            "ORDER BY created_at DESC LIMIT 1",
            t=template,
        )
        return self._open(rows[0][0], rows[0][1], None if rows[0][2] is None else bytes(rows[0][2]))

    def token_from_latest_job(self) -> str:
        job_id, _type, payload, sealed = self.latest_job()
        return self._open(job_id, payload, sealed)

    def _open(self, job_id: uuid.UUID, payload: dict[str, object], sealed: bytes | None) -> str:
        created = self.db.run(
            "app_worker", "SELECT created_at FROM public.background_jobs WHERE id = :i", i=job_id
        )[0][0]
        raw_user = payload.get("user_id")
        opened = open_sealed(
            self.private_key,
            sealed,
            job_id=job_id,
            template=str(payload["template"]),
            user_id=None if raw_user is None else uuid.UUID(str(raw_user)),
            created_at=created,
        )
        assert opened.token is not None
        return opened.token


def headers(csrf: str | None = None, origin: str | None = ORIGIN) -> dict[str, str]:
    out = {"content-type": "application/json"}
    if origin is not None:
        out["origin"] = origin
    if csrf is not None:
        out["x-csrf-token"] = csrf
    return out


@pytest.fixture
def ienv(db: Db, monkeypatch: pytest.MonkeyPatch) -> Iterator[IdentityEnv]:
    key = secrets.token_bytes(32)
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("INSERT INTO public.gate_keys (key_id, key) VALUES (1, :k)"), {"k": key})
    public, private = generate_keypair()
    pepper, csrf = strong_secret(), strong_secret()
    env = {
        "APP_ENV": "test",
        "DATABASE_URL": db.url("app_api"),
        "K_GATE_CURRENT": f"1:{key.hex()}",
        "EMAIL_SEAL_PUBLIC_KEY": public,
        "LIMITER_PEPPER": pepper,
        "CSRF_HMAC_SECRET": csrf,
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app.main import create_app

    app = create_app()
    try:
        yield IdentityEnv(db, app, f"1:{key.hex()}", public, private, pepper, csrf)
    finally:
        engine = app.state.db_engine
        if engine is not None:
            engine.dispose()


Register = Callable[..., object]


def register_and_verify(
    ienv: IdentityEnv, client: TestClient, email: str, *, bind_invite: bool = False
) -> None:
    """``bind_invite``: the invite is created for this email (``registration_invites``
    then holds the address until the user is deleted, RG5)."""
    code = ienv.invite(email if bind_invite else None)
    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "terms_version": "1",
            "privacy_version": "1",
            "invite_code": code,
        },
        headers=headers(),
    )
    assert r.status_code == 202, r.text
    token = ienv.token_from_latest_job()
    r = client.post("/api/v1/auth/verify-email", json={"token": token}, headers=headers())
    assert r.status_code == 204, r.text


def login(client: TestClient, email: str, password: str = PASSWORD) -> str:
    r = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}, headers=headers()
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])
