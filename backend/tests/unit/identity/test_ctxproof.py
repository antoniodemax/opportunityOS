"""Context-proof minting (P1-T10 acceptance 0; DATABASE_SCHEMA 2.5; SEC-DB-15)."""

from __future__ import annotations

import ast
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.platform import ctxproof
from app.platform.ctxproof import Minter, PresessionBinding
from app.platform.tenancy import RequestContext

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "vectors" / "ctx_proof_v1.json").read_text("utf-8")
)["vectors"]
MODULE = Path(ctxproof.__file__)


@pytest.mark.sec("SEC-DB-15")
@pytest.mark.parametrize("v", VECTORS, ids=lambda v: v["name"])
def test_golden_vectors_byte_for_byte(v: dict[str, object]) -> None:
    msg = ctxproof.message(
        key_id=int(v["key_id"]),  # type: ignore[arg-type]
        op=str(v["op"]),
        user_id=v["user_id"],  # type: ignore[arg-type]
        session_id=v["session_id"],  # type: ignore[arg-type]
        reauth_at_us=v["reauth_at_us"],  # type: ignore[arg-type]
        subject=list(v["subject"]),  # type: ignore[call-overload]
        exp_s=int(v["exp"]),  # type: ignore[arg-type]
    )
    assert msg.hex() == v["message_hex"]
    assert ctxproof.mac(bytes.fromhex(str(v["key_hex"])), msg).hex() == v["mac_hex"]


def test_minter_uses_only_the_in_memory_principal() -> None:
    v = next(x for x in VECTORS if x["name"] == "reauth_present")
    reauth_us = int(v["reauth_at_us"])
    reauth = datetime.fromtimestamp(reauth_us // 1_000_000, tz=UTC).replace(
        microsecond=reauth_us % 1_000_000
    )
    exp = int(v["exp"])
    minter = Minter(
        f"{v['key_id']}:{v['key_hex']}",
        now=lambda: datetime.fromtimestamp(exp - 60, tz=UTC),
    )
    ctx = RequestContext(
        user_id=uuid.UUID(str(v["user_id"])),
        role="user",
        session_id=uuid.UUID(str(v["session_id"])),
        email_verified=True,
        reauth_at=reauth,
    )
    proof = minter.mint(str(v["op"]), ctx, list(v["subject"]))
    assert proof.mac.hex() == v["mac_hex"]
    assert proof.exp == datetime.fromtimestamp(exp, tz=UTC)
    assert "redacted" in repr(proof)
    assert v["mac_hex"] not in repr(proof)


def test_presession_binding_has_no_session_fields() -> None:
    v = VECTORS[0]
    exp = int(v["exp"])
    minter = Minter(f"1:{v['key_hex']}", now=lambda: datetime.fromtimestamp(exp - 60, tz=UTC))
    assert minter.mint(str(v["op"]), PresessionBinding(), v["subject"]).mac.hex() == v["mac_hex"]


def test_module_never_reads_a_guc_or_the_database() -> None:
    source = MODULE.read_text("utf-8")
    assert "current_setting" not in source
    tree = ast.parse(source)
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    assert not any(m.startswith(("sqlalchemy", "psycopg", "app.platform.db")) for m in imported)


@pytest.mark.parametrize("bad", ["", "1", "x:00", "0:" + "00" * 32, "1:" + "00" * 31, "1:zz"])
def test_key_parsing_refuses_malformed(bad: str) -> None:
    with pytest.raises(ValueError, match="K_GATE"):
        ctxproof.parse_key(bad)
