"""FR-AUTH-1.3: passwords exist at rest only as salted Argon2id hashes (Phase 1 verification).

"A DB dump test finds no plaintext or reversible values": after registration, a password change
(reauth + ``/me/password``) and a reset (``/auth/password/forgot`` + ``/reset``), the superuser
reads EVERY column of EVERY table of the scratch database (all non-system schemas, every column
cast to text; bytea columns also searched byte-wise) for each password used, as raw text, as
hex (lower and upper case) and as base64 (standard and URL-safe). A canary table proves the scan
finds each encoding (negative control). The stored value is then checked to be an Argon2id PHC
string that verifies only the current password and differs between two users who chose the
same password (salted).

Superuser use is read-only scanning plus the canary table in the scratch DB (TEST_STRATEGY 4.2).
"""

from __future__ import annotations

import base64
import uuid

import pytest
from argon2 import PasswordHasher, Type, extract_parameters
from argon2.exceptions import VerifyMismatchError
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.integration.identity.conftest import (
    PASSWORD,
    IdentityEnv,
    headers,
    login,
    register_and_verify,
)

CHANGED = "second long passphrase 31"
RESET = "third long passphrase 72"


def _needles(password: str) -> dict[str, str]:
    raw = password.encode("utf-8")
    return {
        "raw": password,
        "hex": raw.hex(),
        "HEX": raw.hex().upper(),
        "base64": base64.b64encode(raw).decode("ascii").rstrip("="),
        "base64url": base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="),
    }


def _columns(ienv: IdentityEnv) -> list[tuple[str, str, str, str]]:
    """(schema, table, column, udt) of every column of every base table outside pg_*."""
    rows = ienv.db.run(
        "postgres",
        "SELECT c.table_schema, c.table_name, c.column_name, c.udt_name "
        "FROM information_schema.columns c JOIN information_schema.tables t "
        "  ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
        "WHERE t.table_type = 'BASE TABLE' "
        "  AND c.table_schema NOT IN ('pg_catalog', 'information_schema') "
        "  AND c.table_schema NOT LIKE 'pg_toast%' "
        "ORDER BY 1, 2, 3",
    )
    return [(str(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in rows]


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _scan(ienv: IdentityEnv, passwords: list[str]) -> list[tuple[str, str]]:
    """(column, needle label) of every hit; empty means the dump holds no such value.

    One connection, one query per column: which of the text needles occur in ``col::text``
    (bytea renders as ``\\x<hex>``, so the hex needles cover it), plus a byte-wise search of
    bytea columns for the raw UTF-8 password."""
    labels: list[str] = []
    needles: list[str] = []
    for password in passwords:
        for label, needle in _needles(password).items():
            labels.append(f"{password[:6]}.../{label}")
            needles.append(needle)
    hits: list[tuple[str, str]] = []
    columns = _columns(ienv)
    assert len(columns) > 50  # sanity: the whole migrated schema is being scanned
    with ienv.db.conn("postgres") as conn, conn.begin():
        for schema, table, column, udt in columns:
            ref = f"{_quote(schema)}.{_quote(table)}"
            col = _quote(column)
            where = f"{schema}.{table}.{column}"
            found = conn.execute(
                text(
                    "SELECT i FROM unnest(CAST(:n AS text[])) WITH ORDINALITY AS u(needle, i) "
                    f"WHERE EXISTS (SELECT 1 FROM {ref} WHERE strpos({col}::text, u.needle) > 0)"
                ),
                {"n": needles},
            ).scalars()
            hits.extend((where, labels[int(i) - 1]) for i in found)
            if udt == "bytea":
                for password in passwords:
                    if conn.execute(
                        text(
                            f"SELECT EXISTS (SELECT 1 FROM {ref} WHERE position(:b IN {col}) > 0)"
                        ),
                        {"b": password.encode("utf-8")},
                    ).scalar_one():
                        hits.append((where, f"{password[:6]}.../bytes"))
    return hits


def _reset_token(ienv: IdentityEnv) -> str:
    from app.email.seal import open_sealed

    row = ienv.db.run(
        "app_worker",
        "SELECT id, payload, sealed_secret, created_at FROM public.background_jobs "
        "WHERE payload->>'template' = 'reset_password' ORDER BY created_at DESC LIMIT 1",
    )[0]
    opened = open_sealed(
        ienv.private_key,
        bytes(row[2]),
        job_id=row[0],
        template="reset_password",
        user_id=None,
        created_at=row[3],
    )
    assert opened.token is not None
    return opened.token


def _password_hash(ienv: IdentityEnv, email: str) -> str:
    return str(
        ienv.db.run(
            "postgres",
            "SELECT password_hash FROM public.users WHERE email_normalized = :e",
            e=email,
        )[0][0]
    )


def _change_and_reset(ienv: IdentityEnv, client: TestClient, email: str) -> None:
    csrf = login(client, email)
    r = client.post("/api/v1/auth/reauth", json={"password": PASSWORD}, headers=headers(csrf))
    assert r.status_code == 204, r.text
    r = client.post("/api/v1/me/password", json={"new_password": CHANGED}, headers=headers(csrf))
    assert r.status_code == 204, r.text
    r = client.post("/api/v1/auth/password/forgot", json={"email": email}, headers=headers())
    assert r.status_code == 202, r.text
    r = client.post(
        "/api/v1/auth/password/reset",
        json={"token": _reset_token(ienv), "new_password": RESET},
        headers=headers(),
    )
    assert r.status_code == 204, r.text
    login(client, email, RESET)  # the reset really took effect


@pytest.mark.req("FR-AUTH-1.3")
def test_fr_auth_1_3__no_plaintext_or_reversible_password_anywhere_in_the_database(
    ienv: IdentityEnv,
) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "dump@example.test")
        _change_and_reset(ienv, client, "dump@example.test")
    with ienv.client() as other:  # two more users who both keep the same PASSWORD
        register_and_verify(ienv, other, "twin-a@example.test")
        register_and_verify(ienv, other, "twin-b@example.test")

    # Negative control: the scanner finds every encoding, in text, jsonb and bytea columns.
    canary = f"qa_canary_{uuid.uuid4().hex[:8]}"
    ienv.db.admin(f"CREATE TABLE public.{canary} (t text, j jsonb, b bytea)")
    try:
        for needle in _needles(CHANGED).values():
            ienv.db.run(
                "postgres",
                f"INSERT INTO public.{canary} (t, j) "
                "VALUES (:t, jsonb_build_object('k', CAST(:t AS text)))",
                t=f"prefix {needle} suffix",
            )
        ienv.db.run(
            "postgres",
            f"INSERT INTO public.{canary} (b) VALUES (:b)",
            b=b"\x00\x01" + RESET.encode("utf-8") + b"\xff",
        )
        control = _scan(ienv, [CHANGED, RESET])
        found = {(loc.split(".")[-1], enc.split("/")[-1]) for loc, enc in control}
        for label in _needles(CHANGED):
            assert ("t", label) in found, (label, control)
            assert ("j", label) in found, (label, control)
        assert ("b", "bytes") in found, control
        assert all(loc.startswith(f"public.{canary}.") for loc, _ in control), control
    finally:
        ienv.db.admin(f"DROP TABLE public.{canary}")

    assert _scan(ienv, [PASSWORD, CHANGED, RESET]) == []

    # The stored value: Argon2id PHC string, verifies only the current password, salted.
    stored = _password_hash(ienv, "dump@example.test")
    twin_a = _password_hash(ienv, "twin-a@example.test")
    twin_b = _password_hash(ienv, "twin-b@example.test")
    for value in (stored, twin_a, twin_b):
        assert value.startswith("$argon2id$"), value[:12]
        params = extract_parameters(value)
        assert params.type is Type.ID
        assert params.memory_cost >= 19456
        assert params.time_cost >= 2
    verifier = PasswordHasher()
    assert verifier.verify(stored, RESET)
    for old in (PASSWORD, CHANGED):
        with pytest.raises(VerifyMismatchError):
            verifier.verify(stored, old)
    # Same password, two users: both verify, but salts and hashes differ (no lookup table).
    assert verifier.verify(twin_a, PASSWORD)
    assert verifier.verify(twin_b, PASSWORD)
    assert twin_a != twin_b
    assert twin_a.split("$")[4] != twin_b.split("$")[4]
