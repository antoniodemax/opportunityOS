"""Owner CLI (P1-T09 acceptance 6). Runs as ``app_migrator`` from the owner's machine or the
release step: ``MIGRATOR_DATABASE_URL`` is required here and refused by the API/worker.

    python -m app.cli create-invite [--email E] [--days N]     # code shown once, stored hashed
    python -m app.cli create-admin --email E                   # allowlisted emails only
    python -m app.cli gate-key rotate | gate-key retire --key-id N
    python -m app.cli seal-keygen                              # EMAIL_SEAL_* pair, shown once

FORCE RLS binds app_migrator too (spike M1.1 F2): user-owned writes set ``app.user_id`` to the
row's user with ``set_config(..., true)`` inside the transaction. No HTTP route can create
invites, admins or keys. Output never contains a database URL.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import sys
import uuid

from sqlalchemy import Connection, Engine, create_engine, pool, text

from app.email.seal import generate_keypair
from app.identity.passwords import PasswordHasher, password_problem
from app.identity.tokens import invite_hash, new_invite_code, normalize_email
from app.platform.settings import _is_weak_secret

MAX_INVITE_DAYS = 30


class CliError(Exception):
    pass


def _engine() -> Engine:
    url = os.environ.get("MIGRATOR_DATABASE_URL", "")
    if not url:
        raise CliError("MIGRATOR_DATABASE_URL is not set (the owner CLI runs as app_migrator)")
    return create_engine(
        url,
        poolclass=pool.NullPool,
        hide_parameters=True,
        connect_args={"prepare_threshold": None},
    )


def _pepper() -> str:
    pepper = os.environ.get("LIMITER_PEPPER", "")
    if _is_weak_secret(pepper):
        raise CliError(
            "LIMITER_PEPPER must be the API's strong S4 pepper (invite codes are hashed with it)"
        )
    return pepper


def _audit_cli(
    conn: Connection,
    action: str,
    *,
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    details: dict[str, int] | None = None,
) -> None:
    """Owner-CLI audit event in the ``system`` chain via ``audit_append_cli`` (RG2 L2)."""
    conn.execute(
        text("SELECT public.audit_append_cli(:a, 'success', :st, :sid, NULL, CAST(:d AS jsonb))"),
        {"a": action, "st": subject_type, "sid": subject_id, "d": json.dumps(details or {})},
    )


def create_invite(engine: Engine, *, email: str | None, days: int, pepper: str) -> str:
    if not 1 <= days <= MAX_INVITE_DAYS:
        raise CliError(f"--days must be 1..{MAX_INVITE_DAYS}")
    code = new_invite_code()
    invite_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO public.registration_invites (id, code_hash, email_normalized, "
                "created_by_principal, expires_at) VALUES (:id, :h, :e, :p, now() + "
                "make_interval(days => :d))"
            ),
            {
                "id": invite_id,
                "h": invite_hash(code, pepper),
                "e": None if email is None else normalize_email(email),
                "p": uuid.uuid4(),  # owner CLI principal (no admin user may exist yet)
                "d": days,
            },
        )
        _audit_cli(
            conn, "admin.invite_created", subject_type="registration_invite", subject_id=invite_id
        )
    return code


def create_admin(engine: Engine, *, email: str, password: str, hasher: PasswordHasher) -> uuid.UUID:
    allow = {
        normalize_email(e)
        for e in os.environ.get("ADMIN_EMAIL_ALLOWLIST", "").split(",")
        if e.strip()
    }
    norm = normalize_email(email)
    if norm not in allow:
        raise CliError("email is not on ADMIN_EMAIL_ALLOWLIST")
    problem = password_problem(password)
    if problem is not None:
        raise CliError(f"password rejected: {problem}")
    uid = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(uid)})
        conn.execute(
            text(
                "INSERT INTO public.users (id, email, email_normalized, password_hash, role, "
                "email_verified_at, audit_principal_id) VALUES (:id, :email, :norm, :pw, "
                "'admin', now(), :p)"
            ),
            {
                "id": uid,
                "email": email.strip(),
                "norm": norm,
                "pw": hasher.hash(password),
                "p": uuid.uuid4(),
            },
        )
        conn.execute(
            text(
                "SELECT public.audit_append_cli('admin.admin_created', 'success', 'user', :u, "
                "NULL, '{}'::jsonb)"
            ),
            {"u": uid},
        )
    return uid


def gate_key_rotate(engine: Engine) -> str:
    key = secrets.token_bytes(32)
    with engine.begin() as conn:
        live = conn.execute(
            text(
                "SELECT count(*) FROM public.gate_keys WHERE retired_at IS NULL "
                "OR retired_at > now()"
            )
        ).scalar_one()
        if int(live) >= 2:
            raise CliError("two unretired keys exist; retire the previous one first")
        key_id = int(
            conn.execute(
                text("SELECT COALESCE(max(key_id), 0) + 1 FROM public.gate_keys")
            ).scalar_one()
        )
        conn.execute(
            text("INSERT INTO public.gate_keys (key_id, key) VALUES (:id, :k)"),
            {"id": key_id, "k": key},
        )
        _audit_cli(conn, "admin.gate_key_rotated", details={"count": key_id})
    return f"{key_id}:{key.hex()}"


def gate_key_retire(engine: Engine, key_id: int) -> None:
    with engine.begin() as conn:
        done = conn.execute(
            text(
                "UPDATE public.gate_keys SET retired_at = now() WHERE key_id = :id "
                "AND retired_at IS NULL RETURNING key_id"
            ),
            {"id": key_id},
        ).first()
        if done is not None:
            _audit_cli(conn, "admin.gate_key_retired", details={"count": key_id})
    if done is None:
        raise CliError("no such unretired key")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    inv = sub.add_parser("create-invite")
    inv.add_argument("--email")
    inv.add_argument("--days", type=int, default=7)
    adm = sub.add_parser("create-admin")
    adm.add_argument("--email", required=True)
    gk = sub.add_parser("gate-key")
    gk.add_argument("action", choices=["rotate", "retire"])
    gk.add_argument("--key-id", type=int)
    sub.add_parser("seal-keygen")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "seal-keygen":
            public, private = generate_keypair()
            sys.stdout.write(f"EMAIL_SEAL_PUBLIC_KEY={public}\nEMAIL_SEAL_PRIVATE_KEY={private}\n")
            return 0
        engine = _engine()
        try:
            if args.cmd == "create-invite":
                code = create_invite(engine, email=args.email, days=args.days, pepper=_pepper())
                sys.stdout.write(f"invite code (shown once): {code}\n")
            elif args.cmd == "create-admin":
                first = getpass.getpass("password: ")
                if getpass.getpass("repeat: ") != first:
                    raise CliError("passwords differ")
                create_admin(engine, email=args.email, password=first, hasher=PasswordHasher(2))
                sys.stdout.write("admin created\n")
            elif args.action == "rotate":
                sys.stdout.write(f"K_GATE_CURRENT={gate_key_rotate(engine)}\n")
            else:
                if args.key_id is None:
                    raise CliError("--key-id is required")
                gate_key_retire(engine, args.key_id)
                sys.stdout.write("retired\n")
        finally:
            engine.dispose()
    except CliError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
