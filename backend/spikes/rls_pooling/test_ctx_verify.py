"""T06 acceptance (10): ``gate_keys`` and ``ctx_verify`` (DATABASE_SCHEMA 2.5, SEC-DB-15).

MAC format (golden vectors, Python reference and SQL byte for byte), expiry window, key
rotation, fixed-iteration compare, gate_keys unreadable by app roles, and session-mode binding
to app.user_id/app.session_id through a real session-mode definer (``session_touch``).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError
from tests.conftest import DbCluster
from tests.migrations.conftest import connect
from tests.migrations.schema_assertions import has_function_privilege, has_table_privilege

from spikes.rls_pooling import ctxproof_ref as ref
from spikes.rls_pooling.conftest import SeedUser, SpikeDb

VECTORS: list[dict[str, Any]] = json.loads(
    (Path(__file__).with_name("ctx_proof_v1.json")).read_text(encoding="utf-8")
)["vectors"]
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)

LOOKUP = text(
    "SELECT o_user_id FROM public.auth_lookup_user("
    ":e, ROW(:k, to_timestamp(:x), :m)::public.ctx_proof)"
)
TOUCH = text("SELECT public.session_touch(ROW(:k, to_timestamp(:x), :m)::public.ctx_proof)")


def _sqlstate(exc: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(exc.value.orig, "sqlstate", None)


def _us(value: dt.datetime) -> int:
    delta = value - EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


@pytest.fixture
def api(db_cluster: DbCluster, spike_db: SpikeDb) -> Iterator[Connection]:
    with connect(db_cluster, "app_api", spike_db.name) as conn:
        yield conn


@pytest.fixture
def gate(db_cluster: DbCluster, spike_db: SpikeDb) -> Iterator[Connection]:
    """app_migrator switched to gate_owner (SET-only membership), as TEST_STRATEGY prescribes."""
    with connect(db_cluster, "app_migrator", spike_db.name) as conn, conn.begin():
        conn.exec_driver_sql("SET LOCAL ROLE gate_owner")
        yield conn


# --- MAC format: golden vectors ----------------------------------------------------------------


def test_vector_one_by_hand() -> None:
    """Independent of the reference encoder: the first vector's bytes spelled out."""
    v = VECTORS[0]
    subject = (17).to_bytes(4, "big") + b"user@example.test"
    expected = (
        b"oos-ctx-v1"
        + b"\x00\x00\x00\x011"
        + (16).to_bytes(4, "big")
        + b"auth_lookup_user"
        + b"\x00\x00\x00\x00" * 3  # user, session, reauth_at absent
        + len(subject).to_bytes(4, "big")
        + subject
        + (10).to_bytes(4, "big")
        + b"1760000000"
    )
    assert bytes.fromhex(v["message_hex"]) == expected
    key = bytes.fromhex(v["key_hex"])
    assert hmac.new(key, expected, hashlib.sha256).hexdigest() == v["mac_hex"]


@pytest.mark.sec("SEC-DB-15")
@pytest.mark.parametrize("vector", VECTORS, ids=[v["name"] for v in VECTORS])
def test_vectors_python_reference(vector: dict[str, Any]) -> None:
    msg = ref.message(
        key_id=vector["key_id"],
        op=vector["op"],
        user_id=vector["user_id"],
        session_id=vector["session_id"],
        reauth_at_us=vector["reauth_at_us"],
        subject=vector["subject"],
        exp_s=vector["exp"],
    )
    assert msg.hex() == vector["message_hex"]
    assert ref.mac(bytes.fromhex(vector["key_hex"]), msg).hex() == vector["mac_hex"]


@pytest.mark.sec("SEC-DB-15")
@pytest.mark.parametrize("vector", VECTORS, ids=[v["name"] for v in VECTORS])
def test_vectors_sql_as_gate_owner(gate: Connection, vector: dict[str, Any]) -> None:
    reauth = vector["reauth_at_us"]
    row = gate.execute(
        text(
            "SELECT m, ext.hmac(m, :key, 'sha256') FROM (SELECT public.ctx_message("
            "CAST(:k AS smallint), :op, :u, :s, CAST(:r AS timestamptz), "
            "CAST(:subj AS text[]), to_timestamp(:x)) AS m) q"
        ),
        {
            "key": bytes.fromhex(vector["key_hex"]),
            "k": vector["key_id"],
            "op": vector["op"],
            "u": vector["user_id"],
            "s": vector["session_id"],
            "r": None if reauth is None else EPOCH + dt.timedelta(microseconds=reauth),
            "subj": vector["subject"],
            "x": vector["exp"],
        },
    ).one()
    assert bytes(row[0]).hex() == vector["message_hex"]
    assert bytes(row[1]).hex() == vector["mac_hex"]


def test_boundary_pairs_differ() -> None:
    by_name = {v["name"]: v for v in VECTORS}
    for a, b in (
        ("boundary_op_ab_user_c", "boundary_op_a_user_bc"),
        ("boundary_subject_ab_c", "boundary_subject_a_bc"),
    ):
        assert by_name[a]["message_hex"] != by_name[b]["message_hex"]
        assert by_name[a]["mac_hex"] != by_name[b]["mac_hex"]


# --- gate_keys and the verifier are out of reach of the app roles ------------------------------


@pytest.mark.sec("SEC-DB-15")
@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_gate_keys_unreadable_and_verifier_not_executable(
    db_cluster: DbCluster, spike_db: SpikeDb, role: str
) -> None:
    with connect(db_cluster, role, spike_db.name) as conn:
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES"):
            assert not has_table_privilege(conn, role, "public.gate_keys", privilege)
        for fn in (
            "public.ctx_verify(public.ctx_proof, text, text, uuid, uuid, text[])",
            "public.ctx_message(smallint, text, text, text, timestamptz, text[], timestamptz)",
        ):
            assert not has_function_privilege(conn, role, fn)
        with pytest.raises(DBAPIError) as exc:
            conn.exec_driver_sql("SELECT key FROM public.gate_keys")
        assert _sqlstate(exc) == "42501"


# --- expiry window, tampering, compare ---------------------------------------------------------


def _lookup(
    api: Connection, user: SeedUser, proof: ref.Proof, mac: bytes | None = None
) -> list[Any]:
    with api.begin():
        return list(
            api.execute(
                LOOKUP,
                {
                    "e": user.email_normalized,
                    "k": proof.key_id,
                    "x": proof.exp_s,
                    "m": proof.mac if mac is None else mac,
                },
            ).scalars()
        )


def _presession(spike: SpikeDb, user: SeedUser, *, exp_s: int, key_id: int = 1) -> ref.Proof:
    return ref.mint(
        spike.keys[key_id],
        key_id=key_id,
        op="auth_lookup_user",
        exp_s=exp_s,
        subject=(user.email_normalized,),
    )


@pytest.mark.sec("SEC-DB-15")
@pytest.mark.parametrize(
    ("offset_s", "accepted"),
    [(-5, False), (1, True), (60, True), (115, True), (125, False), (3600, False)],
)
def test_expiry_window(api: Connection, spike_db: SpikeDb, offset_s: int, accepted: bool) -> None:
    user = spike_db.users[2]
    proof = _presession(spike_db, user, exp_s=int(time.time()) + offset_s)
    assert _lookup(api, user, proof) == ([user.id] if accepted else [])


@pytest.mark.sec("SEC-DB-15")
def test_fractional_exp_is_rejected(api: Connection, spike_db: SpikeDb) -> None:
    user = spike_db.users[2]
    exp = int(time.time()) + 60
    proof = _presession(spike_db, user, exp_s=exp)
    with api.begin():
        rows = api.execute(
            LOOKUP, {"e": user.email_normalized, "k": 1, "x": exp + 0.5, "m": proof.mac}
        ).all()
    assert rows == []


@pytest.mark.sec("SEC-DB-15")
@pytest.mark.parametrize(
    "tamper",
    ["first_byte", "last_byte", "short_31", "long_33", "empty", "wrong_op", "unknown_key"],
)
def test_tampered_proofs_are_rejected_without_error(
    api: Connection, spike_db: SpikeDb, tamper: str
) -> None:
    user = spike_db.users[3]
    exp = int(time.time()) + 60
    proof = _presession(spike_db, user, exp_s=exp)
    mac = proof.mac
    if tamper == "first_byte":
        mac = bytes([mac[0] ^ 1]) + mac[1:]
    elif tamper == "last_byte":
        mac = mac[:-1] + bytes([mac[-1] ^ 0x80])
    elif tamper == "short_31":
        mac = mac[:31]
    elif tamper == "long_33":
        mac = mac + b"\x00"
    elif tamper == "empty":
        mac = b""
    elif tamper == "wrong_op":
        mac = ref.mint(
            spike_db.keys[1],
            key_id=1,
            op="token_issue",
            exp_s=exp,
            subject=(user.email_normalized,),
        ).mac
    elif tamper == "unknown_key":
        proof = ref.Proof(key_id=9, exp_s=exp, mac=mac)
    assert _lookup(api, user, proof, mac) == []
    assert _lookup(api, user, _presession(spike_db, user, exp_s=exp)) == [user.id]  # control


@pytest.mark.sec("SEC-DB-15")
def test_compare_is_a_fixed_32_iteration_loop(gate: Connection) -> None:
    src = gate.execute(
        text(
            "SELECT prosrc FROM pg_proc WHERE oid = "
            "'public.ctx_verify(public.ctx_proof, text, text, uuid, uuid, text[])'::regprocedure"
        )
    ).scalar_one()
    start = src.index("FOR v_i IN 0..31 LOOP")
    loop = src[start : src.index("END LOOP;", start)]
    assert "v_diff := v_diff |" in loop
    for early_exit in ("EXIT", "RETURN", "CONTINUE", "IF "):
        assert early_exit not in loop.upper().replace("FOR V_I IN", "")
    assert src.count("octet_length(") >= 2  # lengths checked before the loop
    assert "v_diff = 0" in src[start:]


# --- key rotation ----------------------------------------------------------------------------


@pytest.mark.sec("SEC-DB-15")
def test_key_rotation_previous_key_accepted_until_retired(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb
) -> None:
    import secrets

    spike = fresh_spike_db
    user = spike.users[4]
    spike.keys[2] = secrets.token_bytes(32)
    with connect(db_cluster, "app_migrator", spike.name) as mig, mig.begin():
        mig.execute(
            text("INSERT INTO public.gate_keys (key_id, key) VALUES (2, :k)"), {"k": spike.keys[2]}
        )
    exp = int(time.time()) + 60
    old, new = (_presession(spike, user, exp_s=exp, key_id=k) for k in (1, 2))

    def retire(at: str) -> None:
        with connect(db_cluster, "app_migrator", spike.name) as mig, mig.begin():
            mig.exec_driver_sql(f"UPDATE public.gate_keys SET retired_at = {at} WHERE key_id = 1")

    with connect(db_cluster, "app_api", spike.name) as api:
        assert _lookup(api, user, old) == [user.id]  # both keys during the rotation window
        assert _lookup(api, user, new) == [user.id]
        retire("now() + interval '120 seconds'")  # scheduled retirement: still accepted
        assert _lookup(api, user, old) == [user.id]
        retire("now() - interval '1 second'")  # retired: rejected
        assert _lookup(api, user, old) == []
        assert _lookup(api, user, new) == [user.id]
        forged = ref.mint(
            spike.keys[1],
            key_id=2,
            op="auth_lookup_user",
            exp_s=exp,
            subject=(user.email_normalized,),
        )  # old key under the new id
        assert _lookup(api, user, forged) == []


# --- session modes: bound to app.user_id / app.session_id (APR-T-68/70 shape) ------------------


def _principal(api: Connection, user: SeedUser) -> tuple[uuid.UUID, uuid.UUID, int]:
    """What the API holds in memory after session_lookup (ARCHITECTURE 5.2 step 3)."""
    row = api.execute(
        text("SELECT o_user_id, o_session_id, o_reauth_at FROM public.session_lookup(:h)"),
        {"h": user.session_token_hash},
    ).one()
    return row[0], row[1], _us(row[2])


def _set_gucs(api: Connection, user_id: uuid.UUID, session_id: uuid.UUID) -> None:
    api.execute(
        text("SELECT set_config('app.user_id', :u, true), set_config('app.session_id', :s, true)"),
        {"u": str(user_id), "s": str(session_id)},
    )


def _touch(
    api: Connection,
    spike: SpikeDb,
    uid: uuid.UUID,
    sid: uuid.UUID,
    reauth_us: int,
    op: str = "session_touch",
) -> str:
    exp = int(time.time()) + 60
    proof = ref.mint(
        spike.keys[1],
        key_id=1,
        op=op,
        exp_s=exp,
        user_id=uid,
        session_id=sid,
        reauth_at_us=reauth_us,
    )
    return str(api.execute(TOUCH, {"k": 1, "x": exp, "m": proof.mac}).scalar_one())


@pytest.mark.sec("SEC-DB-15")
def test_session_proof_requires_gucs_from_the_same_principal(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb
) -> None:
    spike = fresh_spike_db
    alice, bob = spike.users[5], spike.users[6]
    with connect(db_cluster, "app_api", spike.name) as api:
        with api.begin():
            uid, sid, reauth = _principal(api, alice)
            _set_gucs(api, uid, sid)  # step (d) before (e): GUCs, then session_touch
            assert _touch(api, spike, uid, sid, reauth) == "ok"
        with api.begin():  # GUCs switched to bob's real session mid-request (injected SQL)
            b_uid, b_sid, _ = _principal(api, bob)
            _set_gucs(api, b_uid, b_sid)
            assert _touch(api, spike, uid, sid, reauth) == "denied"
        with api.begin():  # proof used in a later transaction: GUCs gone
            assert _touch(api, spike, uid, sid, reauth) == "denied"
        with api.begin():  # proof minted for another op
            _set_gucs(api, uid, sid)
            assert _touch(api, spike, uid, sid, reauth, op="session_set_reauth") == "denied"
        with api.begin():  # stale reauth_at in the principal
            _set_gucs(api, uid, sid)
            assert _touch(api, spike, uid, sid, reauth - 1) == "denied"


@pytest.mark.sec("SEC-DB-15")
@pytest.mark.parametrize(
    ("user_index", "mode", "reauth_age", "accepted"),
    [
        (5, "session", "1 minute", True),
        (5, "reauth", "1 minute", True),
        (5, "reauth", "10 minutes", False),
        (5, "admin", "1 minute", False),  # role 'user'
        (0, "admin", "1 minute", True),  # users[0] is the seeded admin
        (0, "admin_reauth", "10 minutes", False),
    ],
)
def test_reauth_and_admin_modes(
    db_cluster: DbCluster,
    fresh_spike_db: SpikeDb,
    user_index: int,
    mode: str,
    reauth_age: str,
    accepted: bool,
) -> None:
    spike = fresh_spike_db
    user = spike.users[user_index]
    with connect(db_cluster, "app_migrator", spike.name) as mig, mig.begin():
        mig.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user.id)})
        reauth_at = mig.execute(
            text(
                f"UPDATE public.sessions SET reauth_at = date_trunc('second', now()) "
                f"- interval '{reauth_age}' WHERE id = :s RETURNING reauth_at"
            ),
            {"s": user.session_id},
        ).scalar_one()
    exp = int(time.time()) + 60
    proof = ref.mint(
        spike.keys[1],
        key_id=1,
        op="spike_op",
        exp_s=exp,
        user_id=user.id,
        session_id=user.session_id,
        reauth_at_us=_us(reauth_at),
        subject=("x",),
    )
    with connect(db_cluster, "app_migrator", spike.name) as conn, conn.begin():
        conn.exec_driver_sql("SET LOCAL ROLE gate_owner")
        _set_gucs(conn, user.id, user.session_id)
        ok = conn.execute(
            text(
                "SELECT public.ctx_verify(ROW(1, to_timestamp(:x), :m)::public.ctx_proof, "
                "'spike_op', :mode, NULL, NULL, ARRAY['x'])"
            ),
            {"x": exp, "m": proof.mac, "mode": mode},
        ).scalar_one()
    assert ok is accepted
