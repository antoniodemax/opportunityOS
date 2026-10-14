"""Owner-CLI admin operations (P1-T22A, M-11, SEC-ADM-05; D8: CLI-only admin until TOTP).

Subcommands of ``python -m app.cli`` (registered by ``app.cli.build_parser``):

    source status                                            # health, last run (EP-ADM-01)
    source enable|disable --source KEY --reason CODE        # kill switch (EP-ADM-03)
    source edit --source KEY [--allowed-hosts H,..] [--listing-hosts H,..] [--confirm TOKEN]
    report list [--status open|resolved|dismissed] [--limit N]                  (EP-ADM-05)
    report resolve --report ID --status resolved|dismissed --reason CODE       (EP-ADM-06)
    job takedown --job ID --reason CODE                                        (EP-ADM-07)
    queue list [--status dead|queued|running] [--limit N]                      (EP-ADM-08)
    queue retry --job ID                                                       (EP-ADM-09)
    user suspend|unsuspend|revoke-sessions --email E                     (FR-ADM-2 equiv.)
    deletion cancel --request ID | deletion replay-ledger --file PATH        (6.3, runbook)

Every write runs as ``app_migrator`` through a 0008 ``cli_*`` SECURITY DEFINER function and
appends ONE event to the ``system`` chain through ``audit_append_cli`` (``actor_type='admin'``)
in the same transaction, with the action and ``details`` keys of ``AUDIT_DETAILS``; the audit
event id is printed. Every write asks for confirmation showing the target (``--yes`` skips it;
a non-interactive run without ``--yes`` is refused). Free-text reasons are refused: ``--reason``
is a code (``^[a-z][a-z0-9_]{0,63}$``) stored as the audit ``reason_code``. Output never
contains a database URL, password, token hash or a user's note unescaped.

The read-only commands (``source status``, ``queue list``, ``report list``) go through 0008/0009
``cli_*`` read definers and are audited as admin reads (one ``admin.*_listed`` event with the
row count); they need no confirmation. ``queue list`` never shows a payload, dedupe key or
sealed secret (the definer cannot read them).

Refuses to run when ``MIGRATOR_DATABASE_URL`` is absent or does not connect as
``app_migrator``, when ``DATABASE_URL`` is set, and when ``APP_ENV`` is set to anything but
``development`` or ``test`` (IMPLEMENTATION_PLAN P1-T22A: never in the API/worker runtime
environment; an unknown value is refused too).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from sqlalchemy import Connection, Engine, create_engine, pool, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, IntegrityError, SQLAlchemyError

from app.audit.chain import validate_details
from app.identity.tokens import normalize_email


class CliAdminError(Exception):
    """A refused admin command; the message is safe to print (no URL, no secret)."""


COMMANDS: Final = frozenset({"source", "report", "job", "queue", "user", "deletion"})

# action -> exact ``details`` keys (the P1-T22 HTTP routes must emit the same, SEC-ADM-05).
# Deviation: DATABASE_SCHEMA 5.4 names ``details.mode`` for takedowns; ``mode`` is not on the
# audit core's key allowlist (0002 DETAIL_KEYS), so the mode is ``to_status``
# (``deleted``/``scrubbed``). Before/after hashes travel as ``hash_prefix`` = "before:after".
AUDIT_DETAILS: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "admin.source_enabled": frozenset({"source_id", "from_status", "to_status"}),
        "admin.source_disabled": frozenset({"source_id", "from_status", "to_status"}),
        "admin.source_hosts_change_requested": frozenset({"source_id", "hash_prefix"}),
        "admin.source_hosts_changed": frozenset({"source_id", "hash_prefix"}),
        "admin.reports_listed": frozenset({"count"}),
        "admin.sources_listed": frozenset({"count"}),
        "admin.queue_listed": frozenset({"count"}),
        "admin.report_resolved": frozenset({"report_id", "from_status", "to_status"}),
        "admin.job_taken_down": frozenset({"job_id", "source_id", "to_status"}),
        "admin.queue_retried": frozenset(
            {"job_id", "job_type", "attempts", "from_status", "to_status"}
        ),
        "admin.user_suspended": frozenset({"count", "from_status", "to_status"}),
        "admin.user_unsuspended": frozenset({"count", "from_status", "to_status"}),
        "admin.user_sessions_revoked": frozenset({"count"}),
        "admin.deletion_cancelled": frozenset(
            {"deletion_request_id", "from_status", "to_status", "count"}
        ),
        "admin.deletion_ledger_replayed": frozenset({"count"}),
        "privacy.user_deleted": frozenset({"hash_prefix"}),
    }
)

# 0008/0009 definers, EXECUTE app_migrator only (asserted by the security tests and SEC-DB-09).
CLI_DEFINERS: Final = (
    "public.cli_source_set_enabled(text, boolean)",
    "public.cli_source_set_hosts(text, text[], text[], text[], text[])",
    "public.cli_job_takedown(uuid, text)",
    "public.cli_report_resolve(uuid, text)",
    "public.cli_job_reports_list(text, integer)",
    "public.cli_queue_retry(uuid)",
    "public.cli_user_set_suspended(text, boolean)",
    "public.cli_user_revoke_sessions(text)",
    "public.cli_deletion_cancel(uuid)",
    "public.cli_deletion_replay(bytea, uuid)",
    "public.cli_deletion_present(bytea[])",
    "public.cli_source_status()",  # 0009 (RG5)
    "public.cli_queue_list(text, integer)",  # 0009 (RG5)
)

REASON_RE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")
# Lower-case LDH host, >= 2 labels, alphabetic TLD (mirrors 0008 HOST_RE).
HOST_RE: Final = re.compile(
    r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.[a-z]([a-z0-9-]{0,61}[a-z0-9])?"
)
MAX_HOSTS: Final = 20
TOKEN_WINDOW_SECONDS: Final = 300  # a confirm token is valid for 5 to 10 minutes
MAX_LEDGER_BYTES: Final = 64 * 1024 * 1024
REPORT_STATUSES: Final = ("open", "resolved", "dismissed")
QUEUE_STATUSES: Final = ("dead", "queued", "running")
# APP_ENV values of the owner's machine; anything else (staging, production, unknown) refuses.
OWNER_APP_ENVS: Final = frozenset({"", "development", "test"})


# --- validation ---------------------------------------------------------------------------------


def reason_code(value: str) -> str:
    if not REASON_RE.fullmatch(value):
        raise CliAdminError(
            "--reason must be a code matching ^[a-z][a-z0-9_]{0,63}$ (no free text)"
        )
    return value


def validate_hosts(hosts: Sequence[str]) -> list[str]:
    result: list[str] = []
    for raw in hosts:
        host = raw.strip()
        if not host:
            continue
        if len(host) > 253 or not HOST_RE.fullmatch(host):
            raise CliAdminError("invalid host (lower-case DNS name, no scheme, port or path)")
        if host not in result:
            result.append(host)
    if not 1 <= len(result) <= MAX_HOSTS:
        raise CliAdminError(f"a host list needs 1..{MAX_HOSTS} hosts")
    return result


def host_list(raw: str) -> list[str]:
    return validate_hosts(raw.split(","))


def _email(value: str) -> str:
    norm = normalize_email(value)
    if not 3 <= len(norm) <= 254 or "@" not in norm:
        raise CliAdminError("--email is not an email address")
    return norm


# --- confirm token for host edits (EP-ADM-04 two-step) ------------------------------------------

HostLists = tuple[list[str], list[str]]  # (allowed_hosts, listing_hosts)


def _lists_hash(lists: HostLists) -> str:
    return hashlib.sha256(json.dumps(list(lists)).encode()).hexdigest()


def hosts_token(source_id: uuid.UUID, old: HostLists, new: HostLists, now: datetime) -> str:
    """Bound to the source, the CURRENT lists, the requested lists and a 5-minute window.

    Review L-3 (decision: document, no nonce): this token is a TYPO AND STALENESS GUARD, not
    an authorization. It is an unkeyed hash anyone with the inputs can recompute; what it
    proves is that the second run applies exactly the lists the first run showed, against the
    register state the first run saw, within ~5-10 minutes. Authorization is the
    ``app_migrator`` credential itself (whoever holds it can change ``sources`` directly). The
    P1-T22 HTTP route needs the keyed HMAC of API_SPEC EP-ADM-04 instead.
    """
    window = int(now.timestamp()) // TOKEN_WINDOW_SECONDS
    return _token(source_id, old, new, window)


def _token(source_id: uuid.UUID, old: HostLists, new: HostLists, window: int) -> str:
    message = json.dumps(["oos-hosts-v1", str(source_id), list(old), list(new), window])
    return hashlib.sha256(message.encode()).hexdigest()[:32]


def hosts_token_valid(
    token: str, source_id: uuid.UUID, old: HostLists, new: HostLists, now: datetime
) -> bool:
    window = int(now.timestamp()) // TOKEN_WINDOW_SECONDS
    return any(
        hmac.compare_digest(token.encode(), _token(source_id, old, new, w).encode())
        for w in (window, window - 1)
    )


# --- ledger (app.privacy.ledger lines) ----------------------------------------------------------


@dataclass(frozen=True)
class LedgerEntry:
    principal_hash: bytes
    completed_at: datetime
    request_id: uuid.UUID | None


_LEDGER_KEYS: Final = frozenset({"audit_principal_hash", "completed_at", "deletion_request_id"})
_HEX64: Final = re.compile(r"[0-9a-f]{64}")


def _ledger_entry(raw: str) -> LedgerEntry:
    try:
        obj = json.loads(raw)
    except ValueError:
        raise ValueError("not JSON") from None
    if not isinstance(obj, dict):
        raise ValueError("not an object")
    if not set(obj) <= _LEDGER_KEYS or not {"audit_principal_hash", "completed_at"} <= set(obj):
        raise ValueError("unexpected or missing keys")
    digest = obj["audit_principal_hash"]
    if not isinstance(digest, str) or not _HEX64.fullmatch(digest):
        raise ValueError("bad audit_principal_hash")
    stamp = obj["completed_at"]
    try:
        completed = datetime.fromisoformat(stamp) if isinstance(stamp, str) else None
    except ValueError:
        completed = None
    if completed is None or completed.tzinfo is None:
        raise ValueError("bad completed_at")
    rid_raw = obj.get("deletion_request_id")
    rid = None
    if rid_raw is not None:
        try:
            rid = uuid.UUID(str(rid_raw))
        except ValueError:
            raise ValueError("bad deletion_request_id") from None
    return LedgerEntry(bytes.fromhex(digest), completed, rid)


def parse_ledger(path: Path) -> list[LedgerEntry]:
    """Validate the WHOLE file first; errors name the line, never its content."""
    try:
        if path.stat().st_size > MAX_LEDGER_BYTES:
            raise CliAdminError("ledger file is too large")
        lines = path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeDecodeError):
        raise CliAdminError("ledger file is not readable (ASCII JSON lines expected)") from None
    entries: list[LedgerEntry] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            entries.append(_ledger_entry(line))
        except ValueError as exc:
            raise CliAdminError(f"ledger line {number}: {exc}; nothing applied") from None
    return entries


# --- results ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AdminResult:
    audit_id: uuid.UUID
    message: str
    mode: str | None = None
    count: int = 0


@dataclass(frozen=True)
class HostsRequest:
    audit_id: uuid.UUID
    token: str
    diff: str


@dataclass(frozen=True)
class ReportRow:
    report_id: uuid.UUID
    job_id: uuid.UUID
    reason: str
    status: str
    created_at: datetime
    resolved_at: datetime | None
    note: str | None


@dataclass(frozen=True)
class ReportListing:
    audit_id: uuid.UUID
    rows: list[ReportRow]


@dataclass(frozen=True)
class ReplayReport:
    audit_id: uuid.UUID | None  # None only when even the summary event could not be written
    deleted: int
    absent: int
    skipped_cancelled: int
    busy: int
    mismatch: int
    aborted: bool = False  # True: stopped mid-run by an error (partially applied)

    def line(self) -> str:
        return (
            f"replayed: deleted={self.deleted} absent={self.absent} "
            f"skipped_cancelled={self.skipped_cancelled} busy={self.busy} "
            f"mismatch={self.mismatch}"
        )


@dataclass(frozen=True)
class SourceStatusRow:
    key: str
    enabled: bool
    owner_decision: str
    last_success_at: datetime | None
    last_error_at: datetime | None
    consecutive_failures: int
    run_status: str | None
    run_outcome: str | None
    run_started_at: datetime | None
    run_finished_at: datetime | None
    items_fetched: int | None
    items_upserted: int | None
    items_unchanged: int | None
    items_quarantined: int | None


@dataclass(frozen=True)
class SourceStatusListing:
    audit_id: uuid.UUID
    rows: list[SourceStatusRow]


@dataclass(frozen=True)
class QueueRow:
    job_id: uuid.UUID
    job_type: str
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None
    run_at: datetime


@dataclass(frozen=True)
class QueueListing:
    audit_id: uuid.UUID
    rows: list[QueueRow]


def _ts(value: datetime | None) -> str:
    return "-" if value is None else value.isoformat()


def format_source_status(row: SourceStatusRow) -> str:
    if row.run_status is None:
        run = "last_run=none"
    else:
        run = (
            f"last_run={row.run_status}/{row.run_outcome or '-'} "
            f"started={_ts(row.run_started_at)} finished={_ts(row.run_finished_at)} "
            f"fetched={row.items_fetched} upserted={row.items_upserted} "
            f"unchanged={row.items_unchanged} quarantined={row.items_quarantined}"
        )
    return (
        f"{row.key} enabled={str(row.enabled).lower()} decision={row.owner_decision} "
        f"last_success={_ts(row.last_success_at)} last_error={_ts(row.last_error_at)} "
        f"failures={row.consecutive_failures} {run}"
    )


def format_queue_row(row: QueueRow) -> str:
    return (
        f"{row.job_id} type={row.job_type} status={row.status} "
        f"attempts={row.attempts}/{row.max_attempts} last_error={row.last_error or '-'} "
        f"run_at={row.run_at.isoformat()}"
    )


def _escape(value: str) -> str:
    """Untrusted user text: no control characters reach the terminal."""
    return value.encode("unicode_escape").decode("ascii")


def format_report(row: ReportRow) -> str:
    note = "" if row.note is None else _escape(row.note)
    return (
        f"{row.report_id} job={row.job_id} reason={row.reason} status={row.status} "
        f'created={row.created_at.isoformat()} note(untrusted)="{note}"'
    )


# --- audit --------------------------------------------------------------------------------------

_AUDIT = text("SELECT public.audit_append_cli(:a, 'success', :st, :sid, :rc, CAST(:d AS jsonb))")


def _audit(
    conn: Connection,
    action: str,
    *,
    subject_type: str | None,
    subject_id: uuid.UUID | None,
    details: Mapping[str, Any],
    reason: str | None = None,
) -> uuid.UUID:
    if set(details) != AUDIT_DETAILS[action]:
        raise RuntimeError(f"audit details keys drifted for {action}")
    clean = validate_details(details)
    event = conn.execute(
        _AUDIT,
        {
            "a": action,
            "st": subject_type,
            "sid": subject_id,
            "rc": reason,
            "d": json.dumps(clean, separators=(",", ":"), sort_keys=True),
        },
    ).scalar_one()
    return uuid.UUID(str(event))


def _call(conn: Connection, sql: str, **params: Any) -> Any:
    return conn.execute(text(sql), params).one()


# --- operations ---------------------------------------------------------------------------------


def _constraint_refusal(exc: IntegrityError) -> CliAdminError:
    name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None) or "unknown"
    hint = ""
    if name == "ck_sources_enable_complete":
        hint = (
            " (the register entry is incomplete or not approved: owner_decision, "
            "terms_reviewed_on, legal_basis, attribution and host lists are required)"
        )
    return CliAdminError(f"refused by database constraint {name}{hint}; nothing changed")


def source_set_enabled(engine: Engine, *, key: str, enabled: bool, reason: str) -> AdminResult:
    reason = reason_code(reason)
    with engine.begin() as conn:
        try:
            outcome, source_id, was = _call(
                conn,
                "SELECT o_outcome, o_source_id, o_was_enabled "
                "FROM public.cli_source_set_enabled(:k, :e)",
                k=key,
                e=enabled,
            )
        except IntegrityError as exc:
            raise _constraint_refusal(exc) from None
        if outcome == "not_found":
            raise CliAdminError("no such source")
        state = {True: "enabled", False: "disabled"}
        event = _audit(
            conn,
            "admin.source_enabled" if enabled else "admin.source_disabled",
            subject_type="source",
            subject_id=source_id,
            reason=reason,
            details={
                "source_id": str(source_id),
                "from_status": state[bool(was)],
                "to_status": state[enabled],
            },
        )
    return AdminResult(event, f"source {key} {state[enabled]} (was {state[bool(was)]})")


def _source_state(conn: Connection, key: str) -> tuple[uuid.UUID, HostLists]:
    row = conn.execute(
        text(
            "SELECT id, allowed_hosts, listing_hosts FROM public.sources WHERE key = :k FOR UPDATE"
        ),
        {"k": key},
    ).first()
    if row is None:
        raise CliAdminError("no such source")
    return row[0], (list(row[1]), list(row[2]))


def _requested(old: HostLists, allowed: list[str] | None, listing: list[str] | None) -> HostLists:
    if allowed is None and listing is None:
        raise CliAdminError("give --allowed-hosts and/or --listing-hosts")
    new = (
        old[0] if allowed is None else validate_hosts(allowed),
        old[1] if listing is None else validate_hosts(listing),
    )
    if new == old:
        raise CliAdminError("the host lists are unchanged")
    return new


def _diff(old: HostLists, new: HostLists) -> str:
    parts = []
    for label, before, after in (
        ("allowed_hosts", old[0], new[0]),
        ("listing_hosts", old[1], new[1]),
    ):
        added = [h for h in after if h not in before]
        removed = [h for h in before if h not in after]
        if added or removed or before != after:
            parts.append(
                f"{label}: {before} -> {after}"
                + "".join(f"\n  + {h}" for h in added)
                + "".join(f"\n  - {h}" for h in removed)
            )
    return "\n".join(parts)


def _hosts_hash_prefix(old: HostLists, new: HostLists) -> str:
    return f"{_lists_hash(old)[:12]}:{_lists_hash(new)[:12]}"


def source_hosts_request(
    engine: Engine,
    *,
    key: str,
    allowed: list[str] | None,
    listing: list[str] | None,
    now: datetime,
) -> HostsRequest:
    """Step 1: print the diff and a confirm token; applies nothing (audited)."""
    if allowed is not None:
        allowed = validate_hosts(allowed)
    if listing is not None:
        listing = validate_hosts(listing)
    with engine.begin() as conn:
        source_id, old = _source_state(conn, key)
        new = _requested(old, allowed, listing)
        event = _audit(
            conn,
            "admin.source_hosts_change_requested",
            subject_type="source",
            subject_id=source_id,
            details={"source_id": str(source_id), "hash_prefix": _hosts_hash_prefix(old, new)},
        )
    return HostsRequest(event, hosts_token(source_id, old, new, now), _diff(old, new))


_STALE_CONFIRM_MSG: Final = (
    "confirm token does not match the current register state and requested lists, or has "
    "expired; run the command again without --confirm"
)


def source_hosts_apply(
    engine: Engine,
    *,
    key: str,
    allowed: list[str] | None,
    listing: list[str] | None,
    token: str,
    now: datetime,
) -> AdminResult:
    """Step 2: apply only with a valid token; disables the source and resets the decision."""
    with engine.begin() as conn:
        source_id, old = _source_state(conn, key)
        new = _requested(old, allowed, listing)
        if not hosts_token_valid(token, source_id, old, new, now):
            raise CliAdminError(_STALE_CONFIRM_MSG)
        (outcome, _sid) = _call(
            conn,
            "SELECT o_outcome, o_source_id FROM public.cli_source_set_hosts(:k, "
            "CAST(:oa AS text[]), CAST(:ol AS text[]), CAST(:na AS text[]), CAST(:nl AS text[]))",
            k=key,
            oa=old[0],
            ol=old[1],
            na=new[0],
            nl=new[1],
        )
        if outcome == "invalid":
            raise CliAdminError("invalid host list")
        if outcome != "ok":
            raise CliAdminError(_STALE_CONFIRM_MSG)
        event = _audit(
            conn,
            "admin.source_hosts_changed",
            subject_type="source",
            subject_id=source_id,
            details={"source_id": str(source_id), "hash_prefix": _hosts_hash_prefix(old, new)},
        )
    return AdminResult(
        event, f"source {key} hosts changed; source disabled, owner_decision reset to pending"
    )


def report_list(engine: Engine, *, status: str, limit: int) -> ReportListing:
    if status not in REPORT_STATUSES:
        raise CliAdminError("--status must be open, resolved or dismissed")
    if not 1 <= limit <= 500:
        raise CliAdminError("--limit must be 1..500")
    with engine.begin() as conn:
        rows = [
            ReportRow(*r)
            for r in conn.execute(
                text(
                    "SELECT report_id, job_id, reason, status, created_at, resolved_at, note "
                    "FROM public.cli_job_reports_list(:s, :n)"
                ),
                {"s": status, "n": limit},
            )
        ]
        event = _audit(
            conn,
            "admin.reports_listed",
            subject_type=None,
            subject_id=None,
            details={"count": len(rows)},
        )
    return ReportListing(event, rows)


def source_status(engine: Engine) -> SourceStatusListing:
    """Read-only (FR-ADM-1.1, NFR-OPS-3): health and the newest run per source; audited."""
    with engine.begin() as conn:
        rows = [
            SourceStatusRow(*r)
            for r in conn.execute(
                text(
                    "SELECT key, enabled, owner_decision, last_success_at, last_error_at, "
                    "consecutive_failures, run_status, run_outcome, run_started_at, "
                    "run_finished_at, items_fetched, items_upserted, items_unchanged, "
                    "items_quarantined FROM public.cli_source_status()"
                )
            )
        ]
        event = _audit(
            conn,
            "admin.sources_listed",
            subject_type=None,
            subject_id=None,
            details={"count": len(rows)},
        )
    return SourceStatusListing(event, rows)


def queue_list(engine: Engine, *, status: str, limit: int) -> QueueListing:
    """Read-only (NFR-REL-3.2): jobs of one status, never payload or sealed secret; audited."""
    if status not in QUEUE_STATUSES:
        raise CliAdminError("--status must be dead, queued or running")
    if not 1 <= limit <= 500:
        raise CliAdminError("--limit must be 1..500")
    with engine.begin() as conn:
        rows = [
            QueueRow(*r)
            for r in conn.execute(
                text(
                    "SELECT job_id, job_type, status, attempts, max_attempts, last_error, run_at "
                    "FROM public.cli_queue_list(:s, :n)"
                ),
                {"s": status, "n": limit},
            )
        ]
        event = _audit(
            conn,
            "admin.queue_listed",
            subject_type=None,
            subject_id=None,
            details={"count": len(rows)},
        )
    return QueueListing(event, rows)


def report_resolve(
    engine: Engine, *, report_id: uuid.UUID, status: str, reason: str
) -> AdminResult:
    if status not in ("resolved", "dismissed"):
        raise CliAdminError("--status must be resolved or dismissed")
    reason = reason_code(reason)
    with engine.begin() as conn:
        outcome, from_status = _call(
            conn,
            "SELECT o_outcome, o_from_status FROM public.cli_report_resolve(:r, :s)",
            r=report_id,
            s=status,
        )
        if outcome == "not_found":
            raise CliAdminError("no such report")
        if outcome == "not_open":
            raise CliAdminError(f"report is not open (status {from_status}); nothing changed")
        if outcome != "ok":
            raise CliAdminError("--status must be resolved or dismissed")
        event = _audit(
            conn,
            "admin.report_resolved",
            subject_type="job_report",
            subject_id=report_id,
            reason=reason,
            details={"report_id": str(report_id), "from_status": "open", "to_status": status},
        )
    return AdminResult(event, f"report {report_id} {status}")


def job_takedown(engine: Engine, *, job_id: uuid.UUID, reason: str) -> AdminResult:
    reason = reason_code(reason)
    with engine.begin() as conn:
        outcome, mode, source_id = _call(
            conn,
            "SELECT o_outcome, o_mode, o_source_id FROM public.cli_job_takedown(:j, :r)",
            j=job_id,
            r=reason,
        )
        if outcome == "not_found":
            raise CliAdminError("no such job")
        if outcome != "ok":
            raise CliAdminError("--reason must be a code")
        event = _audit(
            conn,
            "admin.job_taken_down",
            subject_type="job",
            subject_id=job_id,
            reason=reason,
            details={"job_id": str(job_id), "source_id": str(source_id), "to_status": mode},
        )
    return AdminResult(event, f"job {job_id} taken down ({mode}); tombstone written", mode=mode)


def queue_retry(engine: Engine, *, job_id: uuid.UUID) -> AdminResult:
    with engine.begin() as conn:
        outcome, job_type, attempts = _call(
            conn,
            "SELECT o_outcome, o_type, o_attempts FROM public.cli_queue_retry(:j)",
            j=job_id,
        )
        if outcome == "not_found":
            raise CliAdminError("no such job")
        if outcome == "not_dead":
            raise CliAdminError("job is not dead; only dead-letter jobs are retried")
        if outcome == "conflict":
            raise CliAdminError("a live job with the same dedupe key exists; not requeued")
        event = _audit(
            conn,
            "admin.queue_retried",
            subject_type="background_job",
            subject_id=job_id,
            details={
                "job_id": str(job_id),
                "job_type": str(job_type),
                "attempts": int(attempts),
                "from_status": "dead",
                "to_status": "queued",
            },
        )
    return AdminResult(event, f"job {job_id} ({job_type}) requeued")


def user_set_suspended(engine: Engine, *, email: str, suspend: bool) -> AdminResult:
    norm = _email(email)
    with engine.begin() as conn:
        outcome, user_id, from_status, revoked = _call(
            conn,
            "SELECT o_outcome, o_user_id, o_from_status, o_revoked "
            "FROM public.cli_user_set_suspended(:e, :s)",
            e=norm,
            s=suspend,
        )
        if outcome == "not_found":
            raise CliAdminError("no such user")
        if outcome == "not_active":
            raise CliAdminError(f"user is not active (status {from_status}); nothing changed")
        if outcome == "not_suspended":
            raise CliAdminError(f"user is not suspended (status {from_status}); nothing changed")
        to_status = "suspended" if suspend else "active"
        event = _audit(
            conn,
            "admin.user_suspended" if suspend else "admin.user_unsuspended",
            subject_type="user",
            subject_id=user_id,
            details={"count": int(revoked), "from_status": from_status, "to_status": to_status},
        )
    return AdminResult(
        event, f"user {user_id} {to_status}; sessions revoked: {revoked}", count=int(revoked)
    )


def user_revoke_sessions(engine: Engine, *, email: str) -> AdminResult:
    norm = _email(email)
    with engine.begin() as conn:
        outcome, user_id, revoked = _call(
            conn,
            "SELECT o_outcome, o_user_id, o_revoked FROM public.cli_user_revoke_sessions(:e)",
            e=norm,
        )
        if outcome == "not_found":
            raise CliAdminError("no such user")
        event = _audit(
            conn,
            "admin.user_sessions_revoked",
            subject_type="user",
            subject_id=user_id,
            details={"count": int(revoked)},
        )
    return AdminResult(event, f"user {user_id}: sessions revoked: {revoked}", count=int(revoked))


def deletion_cancel(engine: Engine, *, request_id: uuid.UUID) -> AdminResult:
    with engine.begin() as conn:
        outcome, from_status, jobs = _call(
            conn,
            "SELECT o_outcome, o_from_status, o_jobs_cancelled FROM public.cli_deletion_cancel(:r)",
            r=request_id,
        )
        if outcome == "not_found":
            raise CliAdminError("no such deletion request")
        if outcome == "not_queued":
            raise CliAdminError(
                f"deletion request is not queued (status {from_status}); nothing changed"
            )
        event = _audit(
            conn,
            "admin.deletion_cancelled",
            subject_type="deletion_request",
            subject_id=request_id,
            details={
                "deletion_request_id": str(request_id),
                "from_status": "queued",
                "to_status": "cancelled",
                "count": int(jobs),
            },
        )
    return AdminResult(event, f"deletion request {request_id} cancelled; account active again")


def replay_present(engine: Engine, entries: Sequence[LedgerEntry]) -> int:
    """How many ledger principals still exist (shown in the confirmation; nothing changes)."""
    with engine.begin() as conn:
        return int(
            conn.execute(
                text("SELECT public.cli_deletion_present(CAST(:h AS bytea[]))"),
                {"h": sorted({e.principal_hash for e in entries})},
            ).scalar_one()
        )


class ReplayAborted(Exception):
    """A replay stopped mid-run; ``report`` holds what WAS applied (partially applied)."""

    def __init__(self, report: ReplayReport) -> None:
        super().__init__("replay partially applied")
        self.report = report


_REPLAY_OUTCOMES: Final = ("deleted", "absent", "skipped_cancelled", "busy", "mismatch")


def _replay_entry(conn: Connection, entry: LedgerEntry) -> str:
    """One principal in one transaction: the definer plus its audit event."""
    (outcome,) = _call(
        conn,
        "SELECT o_outcome FROM public.cli_deletion_replay(:h, :r)",
        h=entry.principal_hash,
        r=entry.request_id,
    )
    if outcome not in _REPLAY_OUTCOMES:
        raise CliAdminError("unexpected replay outcome")
    if outcome == "deleted":
        _audit(
            conn,
            "privacy.user_deleted",
            subject_type="deletion_request" if entry.request_id else None,
            subject_id=entry.request_id,
            details={"hash_prefix": entry.principal_hash.hex()[:16]},
        )
    return str(outcome)


def deletion_replay(engine: Engine, *, path: Path, yes: bool = True) -> ReplayReport:
    """Restore runbook: re-delete every ledger principal still present (idempotent).

    Order (review M-1): parse and validate the WHOLE file, count the principals present,
    confirm showing both numbers (the CLI passes ``yes`` from ``--yes``; a direct call is an
    explicit decision), then one transaction per entry. The ``admin.deletion_ledger_replayed``
    summary is written in ``finally``, so a run that stops mid-way still records how many
    principals were deleted; it then raises ``ReplayAborted`` with the partial counts.
    """
    entries = parse_ledger(path)
    present = replay_present(engine, entries)
    confirm(
        f"replay deletion ledger {path}: {len(entries)} entries, {present} principals present "
        "(each present principal is deleted)",
        yes,
    )
    counts = dict.fromkeys(_REPLAY_OUTCOMES, 0)
    aborted = False
    event: uuid.UUID | None = None
    try:
        for entry in entries:
            with engine.begin() as conn:
                counts[_replay_entry(conn, entry)] += 1
    except (SQLAlchemyError, CliAdminError):
        aborted = True
    finally:
        try:
            with engine.begin() as conn:
                event = _audit(
                    conn,
                    "admin.deletion_ledger_replayed",
                    subject_type=None,
                    subject_id=None,
                    details={"count": counts["deleted"]},
                )
        except SQLAlchemyError:
            aborted = True
    report = ReplayReport(event, aborted=aborted, **counts)
    if aborted:
        raise ReplayAborted(report)
    return report


# --- argparse wiring ----------------------------------------------------------------------------


def register(sub: Any) -> None:
    """Add the admin subcommands to ``python -m app.cli``'s subparsers."""
    yes = argparse.ArgumentParser(add_help=False)
    yes.add_argument("--yes", action="store_true", help="skip the confirmation prompt")

    src = sub.add_parser("source").add_subparsers(dest="action", required=True)
    src.add_parser("status")
    for name in ("enable", "disable"):
        p = src.add_parser(name, parents=[yes])
        p.add_argument("--source", required=True)
        p.add_argument("--reason", required=True)
    edit = src.add_parser("edit", parents=[yes])
    edit.add_argument("--source", required=True)
    edit.add_argument("--allowed-hosts", type=host_list_arg)
    edit.add_argument("--listing-hosts", type=host_list_arg)
    edit.add_argument("--confirm")

    rep = sub.add_parser("report").add_subparsers(dest="action", required=True)
    lst = rep.add_parser("list")
    lst.add_argument("--status", default="open", choices=REPORT_STATUSES)
    lst.add_argument("--limit", type=int, default=50)
    res = rep.add_parser("resolve", parents=[yes])
    res.add_argument("--report", required=True, type=uuid.UUID)
    res.add_argument("--status", required=True, choices=("resolved", "dismissed"))
    res.add_argument("--reason", required=True)

    job = sub.add_parser("job").add_subparsers(dest="action", required=True)
    td = job.add_parser("takedown", parents=[yes])
    td.add_argument("--job", required=True, type=uuid.UUID)
    td.add_argument("--reason", required=True)

    queue = sub.add_parser("queue").add_subparsers(dest="action", required=True)
    qlist = queue.add_parser("list")
    qlist.add_argument("--status", default="dead", choices=QUEUE_STATUSES)
    qlist.add_argument("--limit", type=int, default=50)
    retry = queue.add_parser("retry", parents=[yes])
    retry.add_argument("--job", required=True, type=uuid.UUID)

    user = sub.add_parser("user").add_subparsers(dest="action", required=True)
    for name in ("suspend", "unsuspend", "revoke-sessions"):
        user.add_parser(name, parents=[yes]).add_argument("--email", required=True)

    dele = sub.add_parser("deletion").add_subparsers(dest="action", required=True)
    cancel = dele.add_parser("cancel", parents=[yes])
    cancel.add_argument("--request", required=True, type=uuid.UUID)
    dele.add_parser("replay-ledger", parents=[yes]).add_argument("--file", required=True, type=Path)


def host_list_arg(raw: str) -> list[str]:
    try:
        return host_list(raw)
    except CliAdminError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def preflight() -> str:
    """The migrator URL (never printed). Refuses the API/worker runtime environment."""
    if os.environ.get("APP_ENV", "") not in OWNER_APP_ENVS:
        raise CliAdminError(
            "APP_ENV is set to a runtime or unknown environment: refusing to run (the owner "
            "CLI runs on the owner's machine with APP_ENV unset, development or test)"
        )
    if os.environ.get("DATABASE_URL"):
        raise CliAdminError(
            "DATABASE_URL is set: refusing to run inside the API/worker runtime environment "
            "(run the owner CLI from the owner's machine with MIGRATOR_DATABASE_URL only)"
        )
    url = os.environ.get("MIGRATOR_DATABASE_URL", "")
    if not url:
        raise CliAdminError("MIGRATOR_DATABASE_URL is not set (the owner CLI runs as app_migrator)")
    try:
        user = make_url(url).username
    except ArgumentError:
        raise CliAdminError("MIGRATOR_DATABASE_URL is not a database URL") from None
    if user != "app_migrator":
        raise CliAdminError("MIGRATOR_DATABASE_URL must connect as app_migrator")
    return url


def confirm(target: str, yes: bool) -> None:
    if yes:
        return
    if not sys.stdin.isatty():
        raise CliAdminError("confirmation required: run interactively or pass --yes")
    answer = input(f"{target}\nType 'yes' to continue: ")
    if answer.strip().lower() != "yes":
        raise CliAdminError("not confirmed; nothing changed")


def _target(args: argparse.Namespace) -> str | None:
    """The confirmation line, or None for read-only commands."""
    cmd, action = args.cmd, args.action
    if (cmd, action) in (("report", "list"), ("source", "status"), ("queue", "list")):
        return None
    if cmd == "source":
        if action == "edit":
            step = "APPLY host change to" if args.confirm else "request a host change for"
            return f"{step} source {args.source}"
        return f"{action} source {args.source} (reason {args.reason})"
    if cmd == "report":
        return f"mark report {args.report} {args.status}"
    if cmd == "job":
        return f"take down job {args.job} (reason {args.reason})"
    if cmd == "queue":
        return f"requeue dead job {args.job}"
    if cmd == "user":
        return f"{action} user {normalize_email(args.email)}"
    if action == "cancel":
        return f"cancel deletion request {args.request}"
    return None  # replay-ledger confirms inside deletion_replay, after validating the file


def _dispatch(engine: Engine, args: argparse.Namespace) -> list[str]:
    cmd, action = args.cmd, args.action
    now = datetime.now().astimezone()
    if cmd == "source" and action == "status":
        sources = source_status(engine)
        return [format_source_status(row) for row in sources.rows] + [
            f"{len(sources.rows)} source(s)",
            f"audit event: {sources.audit_id}",
        ]
    if cmd == "queue" and action == "list":
        queued = queue_list(engine, status=args.status, limit=args.limit)
        return [format_queue_row(row) for row in queued.rows] + [
            f"{len(queued.rows)} job(s) with status {args.status}",
            f"audit event: {queued.audit_id}",
        ]
    if cmd == "source" and action in ("enable", "disable"):
        r = source_set_enabled(
            engine, key=args.source, enabled=action == "enable", reason=args.reason
        )
        return [r.message, f"audit event: {r.audit_id}"]
    if cmd == "source":
        if args.confirm is None:
            req = source_hosts_request(
                engine,
                key=args.source,
                allowed=args.allowed_hosts,
                listing=args.listing_hosts,
                now=now,
            )
            return [
                req.diff,
                "nothing applied; re-run with the same lists and --confirm "
                f"{req.token} within 5 minutes",
                f"audit event: {req.audit_id}",
            ]
        r = source_hosts_apply(
            engine,
            key=args.source,
            allowed=args.allowed_hosts,
            listing=args.listing_hosts,
            token=args.confirm,
            now=now,
        )
        return [r.message, f"audit event: {r.audit_id}"]
    if cmd == "report" and action == "list":
        listing = report_list(engine, status=args.status, limit=args.limit)
        return [format_report(row) for row in listing.rows] + [
            f"{len(listing.rows)} report(s)",
            f"audit event: {listing.audit_id}",
        ]
    if cmd == "report":
        r = report_resolve(engine, report_id=args.report, status=args.status, reason=args.reason)
    elif cmd == "job":
        r = job_takedown(engine, job_id=args.job, reason=args.reason)
    elif cmd == "queue":
        r = queue_retry(engine, job_id=args.job)
    elif cmd == "user" and action == "revoke-sessions":
        r = user_revoke_sessions(engine, email=args.email)
    elif cmd == "user":
        r = user_set_suspended(engine, email=args.email, suspend=action == "suspend")
    elif action == "cancel":
        r = deletion_cancel(engine, request_id=args.request)
    else:
        rep = deletion_replay(engine, path=args.file, yes=bool(args.yes))
        lines = [rep.line(), f"audit event: {rep.audit_id}"]
        if rep.busy or rep.mismatch:
            raise _Partial(lines)
        return lines
    return [r.message, f"audit event: {r.audit_id}"]


class _Partial(Exception):
    def __init__(self, lines: list[str]) -> None:
        super().__init__("partial")
        self.lines = lines


def run(args: argparse.Namespace) -> int:
    engine: Engine | None = None
    try:
        url = preflight()
        target = _target(args)
        if target is not None:
            confirm(target, bool(getattr(args, "yes", False)))
        engine = create_engine(
            url,
            poolclass=pool.NullPool,
            hide_parameters=True,
            connect_args={"prepare_threshold": None},
        )
        lines = _dispatch(engine, args)
    except _Partial as partial:
        sys.stdout.write("\n".join(partial.lines) + "\n")
        sys.stderr.write(
            "error: some entries were not applied (busy: a job of the user is running, stop "
            "the worker and replay again; mismatch: the entry's request id names another "
            "principal, investigate the ledger)\n"
        )
        return 1
    except ReplayAborted as stopped:
        sys.stdout.write(stopped.report.line() + "\n")
        if stopped.report.audit_id is not None:
            sys.stdout.write(f"audit event: {stopped.report.audit_id}\n")
        sys.stderr.write(
            "error: replay stopped by an error and was partially applied (counts above); fix "
            "the cause and replay again (replay is idempotent)\n"
        )
        return 3
    except CliAdminError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    except SQLAlchemyError as exc:
        # never the statement, parameters or URL; only the driver error class
        name = type(getattr(exc, "orig", None) or exc).__name__
        sys.stderr.write(f"error: the database refused the operation ({name}); nothing changed\n")
        return 2
    finally:
        if engine is not None:
            engine.dispose()
    sys.stdout.write("\n".join(lines) + "\n")
    return 0
