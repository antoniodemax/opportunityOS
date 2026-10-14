"""Owner CLI (P1-T09 acceptance 6). Runs as ``app_migrator`` from the owner's machine or the
release step: ``MIGRATOR_DATABASE_URL`` is required here and refused by the API/worker.

    python -m app.cli create-invite [--email E] [--days N]     # code shown once, stored hashed
    python -m app.cli create-admin --email E                   # allowlisted emails only
    python -m app.cli gate-key rotate | gate-key retire --key-id N
    python -m app.cli seal-keygen                              # EMAIL_SEAL_* pair, shown once
    python -m app.cli ingest-fixtures [--hold | --release]     # DEV/TEST ONLY, no network
    python -m app.cli source|report|job|queue|user|deletion ... # admin ops (app.cli_admin)

The DB commands (create-invite, create-admin, gate-key) refuse unless ``APP_ENV`` is unset,
``development`` or ``test`` (``cli_admin.OWNER_APP_ENVS``) and refuse a set ``DATABASE_URL``
(never the API/worker runtime, as ``cli_admin.preflight``); a
database refusal is exit 2 with the driver error class only (never the statement, a value or
the URL). ``ingest-fixtures`` keeps its own development/test-only rule; ``seal-keygen`` touches
no database.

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
from pathlib import Path

import httpx
from sqlalchemy import Connection, Engine, create_engine, pool, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app import cli_admin
from app.email.seal import generate_keypair
from app.identity.passwords import PasswordHasher, password_problem
from app.identity.tokens import invite_hash, new_invite_code, normalize_email
from app.platform.settings import _is_weak_secret
from app.sources.ingest import Ingestor, PassReport
from app.sources.safe_http import SafeHttpClient

MAX_INVITE_DAYS = 30
OWNER_DB_COMMANDS = frozenset({"create-invite", "create-admin", "gate-key"})


class CliError(Exception):
    pass


def _owner_env_check() -> None:
    """Same rule as ``cli_admin.preflight`` (minus the URL-user check ``_engine`` leaves to the
    database): never in the API/worker runtime environment."""
    if os.environ.get("APP_ENV", "") not in cli_admin.OWNER_APP_ENVS:
        raise CliError(
            "APP_ENV is set to a runtime or unknown environment: refusing to run (the owner "
            "CLI runs on the owner's machine with APP_ENV unset, development or test)"
        )
    if os.environ.get("DATABASE_URL"):
        raise CliError(
            "DATABASE_URL is set: refusing to run inside the API/worker runtime environment "
            "(run the owner CLI from the owner's machine with MIGRATOR_DATABASE_URL only)"
        )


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
    try:
        _insert_admin(engine, uid, email, norm, hasher.hash(password))
    except IntegrityError as exc:
        name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if name == "uq_users_email_normalized":
            raise CliError("an account with this email already exists; nothing changed") from None
        raise CliError("the database refused the admin account; nothing changed") from None
    return uid


def _insert_admin(engine: Engine, uid: uuid.UUID, email: str, norm: str, pw_hash: str) -> None:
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
                "pw": pw_hash,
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


FIXTURE_ENVS = frozenset({"development", "test"})
FIXTURE_SOURCE_KEY = "jobicy"
FIXTURE_SOURCE_NAME = "Jobicy (synthetic fixture)"
FIXTURE_PAGES = ("synthetic_page1_normal.json", "synthetic_page2_continuation.json")
FIXTURE_EMPTY = "synthetic_page_empty.json"
FIXTURE_STATUS = "synthetic_status_active_closed_unknown.json"
_FIXTURE_IP = "93.184.215.14"  # handed to the SSRF guard only; MockTransport opens no socket
_DEFAULT_FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "jobicy"


def _fixture_response(directory: Path, name: str) -> httpx.Response:
    fixture = json.loads((directory / name).read_text(encoding="utf-8"))
    return httpx.Response(
        int(fixture["status"]),
        headers=fixture["headers"],
        stream=httpx.ByteStream(json.dumps(fixture["body"]).encode("utf-8")),
    )


HOLD_PREFIX = "[dev fixture hold] "
HOLD_UNTIL = "9999-12-31T00:00:00+00:00"  # never due: the worker's run_due cannot claim it


def _fixture_env_check() -> None:
    if os.environ.get("APP_ENV", "") not in FIXTURE_ENVS:
        raise CliError("ingest-fixtures runs only with APP_ENV=development or APP_ENV=test")


def ingest_fixtures(engine: Engine, *, fixtures_dir: Path, hold: bool = False) -> PassReport | None:
    """Dev-only: run the SYNTHETIC Jobicy fixtures through the real ingestion path.

    Refuses unless ``APP_ENV`` is development or test. HTTP is an ``httpx.MockTransport``
    behind the real ``SafeHttpClient`` (no network). The source register entry is enabled only
    inside ONE outer database transaction (each ``Ingestor`` unit runs as a SAVEPOINT on the
    same connection) and restored before that transaction commits, so no other connection,
    including a running worker, ever sees the Jobicy source enabled (D-001: live ingestion is
    not authorized). The source ``name`` is set to ``FIXTURE_SOURCE_NAME`` so every fixture
    job is labelled as synthetic wherever the UI shows its provenance.

    Job visibility requires an enabled source (the kill switch, DATABASE_SCHEMA 5.3), so after
    the default run the fixture jobs exist but are hidden. ``hold=True`` (``--hold``) is the
    explicit, reversible opt-in to see them locally: the row stays enabled with
    ``next_run_at`` = year 9999, so the worker's schedule never claims it (no live fetch), and
    ``owner_decision_note`` carries ``HOLD_PREFIX``. Only a ``pending`` register entry may be
    held (a real owner decision is never overwritten). ``release_fixture_hold`` undoes it.
    """
    _fixture_env_check()
    if not (fixtures_dir / FIXTURE_PAGES[0]).is_file():
        raise CliError("fixture directory not found (pass --fixtures-dir)")

    remaining = list(FIXTURE_PAGES)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/status"):
            return _fixture_response(fixtures_dir, FIXTURE_STATUS)
        name = remaining.pop(0) if remaining else FIXTURE_EMPTY
        return _fixture_response(fixtures_dir, name)

    def http_factory(adapter_key: str, allowed_hosts: frozenset[str]) -> SafeHttpClient:
        if adapter_key != FIXTURE_SOURCE_KEY:
            raise CliError(f"unexpected adapter {adapter_key!r}")
        return SafeHttpClient(
            allowed_hosts,
            resolver=lambda host, port: [_FIXTURE_IP],
            transport=httpx.MockTransport(handler),
        )

    with engine.connect() as conn, conn.begin():
        saved = (
            conn.execute(
                text(
                    "SELECT enabled, owner_decision, terms_reviewed_on, owner_decision_on, "
                    "owner_decision_note FROM public.sources WHERE key = :k FOR UPDATE"
                ),
                {"k": FIXTURE_SOURCE_KEY},
            )
            .mappings()
            .first()
        )
        if saved is None:
            raise CliError("the jobicy source register row is missing (run migrations)")
        note = str(saved["owner_decision_note"] or "")
        held = note.startswith(HOLD_PREFIX)
        if hold and not held and saved["owner_decision"] != "pending":
            raise CliError("--hold is only for a pending register entry; not changing it")
        conn.execute(
            text(
                "UPDATE public.sources SET name = :n, owner_decision = 'approved', "
                "terms_reviewed_on = COALESCE(terms_reviewed_on, CURRENT_DATE), "
                "owner_decision_on = COALESCE(owner_decision_on, CURRENT_DATE), "
                "enabled = true, next_run_at = NULL WHERE key = :k"
            ),
            {"n": FIXTURE_SOURCE_NAME, "k": FIXTURE_SOURCE_KEY},
        )
        factory = sessionmaker(
            bind=conn,
            autoflush=False,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        report = Ingestor(factory, http_factory).run_source(FIXTURE_SOURCE_KEY)
        if hold or held:
            conn.execute(
                text(
                    "UPDATE public.sources SET next_run_at = CAST(:h AS timestamptz), "
                    "owner_decision_note = :note WHERE key = :k"
                ),
                {
                    "h": HOLD_UNTIL,
                    "note": note if held else HOLD_PREFIX + note,
                    "k": FIXTURE_SOURCE_KEY,
                },
            )
        else:
            conn.execute(
                text(
                    "UPDATE public.sources SET enabled = :e, owner_decision = :d, "
                    "terms_reviewed_on = :t, owner_decision_on = :o WHERE key = :k"
                ),
                {
                    "e": saved["enabled"],
                    "d": saved["owner_decision"],
                    "t": saved["terms_reviewed_on"],
                    "o": saved["owner_decision_on"],
                    "k": FIXTURE_SOURCE_KEY,
                },
            )
    return report


def release_fixture_hold(engine: Engine) -> bool:
    """Undo ``--hold``: back to the seeded state (disabled, pending, no review dates)."""
    _fixture_env_check()
    with engine.begin() as conn:
        done = conn.execute(
            text(
                "UPDATE public.sources SET enabled = false, owner_decision = 'pending', "
                "terms_reviewed_on = NULL, owner_decision_on = NULL, next_run_at = NULL, "
                "owner_decision_note = substr(owner_decision_note, :n) "
                "WHERE key = :k AND starts_with(owner_decision_note, :p) RETURNING key"
            ),
            {"n": len(HOLD_PREFIX) + 1, "k": FIXTURE_SOURCE_KEY, "p": HOLD_PREFIX},
        ).first()
    return done is not None


def build_parser() -> argparse.ArgumentParser:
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
    fx = sub.add_parser("ingest-fixtures")
    fx.add_argument("--fixtures-dir", type=Path, default=_DEFAULT_FIXTURES)
    mode = fx.add_mutually_exclusive_group()
    mode.add_argument("--hold", action="store_true", help="keep fixture jobs visible locally")
    mode.add_argument("--release", action="store_true", help="undo --hold, ingest nothing")
    cli_admin.register(sub)  # P1-T22A owner admin operations
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd in cli_admin.COMMANDS:
        return cli_admin.run(args)
    try:
        if args.cmd == "seal-keygen":
            public, private = generate_keypair()
            sys.stdout.write(f"EMAIL_SEAL_PUBLIC_KEY={public}\nEMAIL_SEAL_PRIVATE_KEY={private}\n")
            return 0
        if args.cmd == "ingest-fixtures":
            _fixture_env_check()
        if args.cmd in OWNER_DB_COMMANDS:
            _owner_env_check()
        engine = _engine()
        try:
            if args.cmd == "ingest-fixtures" and args.release:
                released = release_fixture_hold(engine)
                sys.stdout.write("hold released\n" if released else "no hold to release\n")
            elif args.cmd == "ingest-fixtures":
                report = ingest_fixtures(engine, fixtures_dir=args.fixtures_dir, hold=args.hold)
                if report is None:
                    raise CliError("jobicy source was not claimed (leased or missing)")
                sys.stdout.write(
                    f"ingest-fixtures: status={report.status} outcome={report.outcome} "
                    f"fetched={report.fetched} upserted={report.upserted} "
                    f"unchanged={report.unchanged} quarantined={report.quarantined} "
                    f"closed={report.closed}\n"
                )
            elif args.cmd == "create-invite":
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
    except SQLAlchemyError as exc:
        # never the statement, parameters, DETAIL or URL; only the driver error class
        name = type(getattr(exc, "orig", None) or exc).__name__
        sys.stderr.write(f"error: the database refused the operation ({name}); nothing changed\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
