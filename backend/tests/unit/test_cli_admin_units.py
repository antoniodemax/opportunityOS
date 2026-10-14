"""Pure parts of the owner-CLI admin commands (P1-T22A): validation, tokens, ledger parse."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app import cli, cli_admin
from app.cli_admin import AUDIT_DETAILS, CliAdminError

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=UTC)
SID = uuid.UUID("0b6f3f0e-6a8e-4c39-9b8e-2f1f6e0a5c01")


@pytest.mark.parametrize("value", ["kill_switch", "a", "dmca_notice_2026"])
def test_reason_codes_accepted(value: str) -> None:
    assert cli_admin.reason_code(value) == value


@pytest.mark.parametrize("value", ["", "Kill", "two words", "x" * 65, "1abc", "a-b", "é"])
def test_reason_codes_rejected(value: str) -> None:
    with pytest.raises(CliAdminError, match="reason"):
        cli_admin.reason_code(value)


def test_host_list_validation() -> None:
    assert cli_admin.host_list("jobicy.com, api.jobicy.com") == ["jobicy.com", "api.jobicy.com"]
    assert cli_admin.host_list("a.io,a.io") == ["a.io"]  # duplicates collapse, order kept
    for bad in ("", ",", "JOBICY.COM", "jobicy.com:443", "-a.com", "a_b.com", "1.2.3.4", "com"):
        with pytest.raises(CliAdminError, match="host"):
            cli_admin.host_list(bad)
    with pytest.raises(CliAdminError, match="host"):
        cli_admin.host_list(",".join(f"h{i}.example.org" for i in range(21)))


def test_confirm_token_binds_state_and_window() -> None:
    old = (["jobicy.com"], ["jobicy.com"])
    new = (["jobicy.com", "api.jobicy.com"], ["jobicy.com"])
    token = cli_admin.hosts_token(SID, old, new, NOW)
    assert cli_admin.hosts_token_valid(token, SID, old, new, NOW + timedelta(minutes=4))
    assert not cli_admin.hosts_token_valid(token, SID, old, new, NOW + timedelta(minutes=11))
    assert not cli_admin.hosts_token_valid(token, SID, new, new, NOW)
    assert not cli_admin.hosts_token_valid(token, uuid.uuid4(), old, new, NOW)
    assert not cli_admin.hosts_token_valid("", SID, old, new, NOW)


def _line(**over: object) -> str:
    entry: dict[str, object] = {
        "audit_principal_hash": "ab" * 32,
        "completed_at": "2026-10-12T12:00:00+00:00",
    }
    entry.update(over)
    return json.dumps(entry)


def test_parse_ledger_accepts_both_line_versions(tmp_path: Path) -> None:
    rid = uuid.uuid4()
    path = tmp_path / "l.jsonl"
    path.write_text(_line() + "\n\n" + _line(deletion_request_id=str(rid)) + "\n")
    entries = cli_admin.parse_ledger(path)
    assert [e.request_id for e in entries] == [None, rid]
    assert entries[0].principal_hash == bytes.fromhex("ab" * 32)


def test_parse_ledger_errors_name_the_line_not_the_content(tmp_path: Path) -> None:
    path = tmp_path / "l.jsonl"
    path.write_text(_line() + "\n" + _line(audit_principal_hash="zz" * 32) + "\n")
    with pytest.raises(CliAdminError, match="line 2") as info:
        cli_admin.parse_ledger(path)
    assert "zz" not in str(info.value)
    with pytest.raises(CliAdminError, match="not readable"):
        cli_admin.parse_ledger(tmp_path / "missing.jsonl")


def test_audit_details_use_only_allowlisted_keys() -> None:
    """Every details key must be on the audit core's allowlist (0002 DETAIL_KEYS)."""
    import importlib

    allowed = set(importlib.import_module("migrations.versions.0002_audit_queue").DETAIL_KEYS)
    for action, keys in AUDIT_DETAILS.items():
        assert keys <= allowed, action
        assert action.startswith(("admin.", "privacy.user_deleted"))


def test_every_admin_subcommand_is_registered() -> None:
    parser_help = []
    for argv in (
        ["source", "enable", "--source", "s", "--reason", "r"],
        ["source", "disable", "--source", "s", "--reason", "r"],
        ["source", "edit", "--source", "s", "--allowed-hosts", "a.io"],
        ["report", "list"],
        ["report", "resolve", "--report", str(SID), "--status", "resolved", "--reason", "r"],
        ["job", "takedown", "--job", str(SID), "--reason", "r"],
        ["queue", "retry", "--job", str(SID)],
        ["user", "suspend", "--email", "a@b.io"],
        ["user", "unsuspend", "--email", "a@b.io"],
        ["user", "revoke-sessions", "--email", "a@b.io"],
        ["deletion", "cancel", "--request", str(SID)],
        ["deletion", "replay-ledger", "--file", "x.jsonl"],
    ):
        parser_help.append(cli.build_parser().parse_args(argv).cmd)
    assert set(parser_help) == {"source", "report", "job", "queue", "user", "deletion"}


_MIGRATOR = "postgresql+psycopg://app_migrator:pw@h/db"


@pytest.mark.parametrize("value", ["staging", "production", "Production", "prod", " ", "x"])
def test_admin_commands_refuse_a_runtime_or_unknown_app_env(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """IMPLEMENTATION_PLAN P1-T22A: the CLI refuses when APP_ENV names the API/worker runtime;
    anything other than unset/development/test is refused (fail closed, RG5 L)."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", _MIGRATOR)
    monkeypatch.setenv("APP_ENV", value)
    with pytest.raises(CliAdminError, match="APP_ENV") as info:
        cli_admin.preflight()
    assert "pw" not in str(info.value)


@pytest.mark.parametrize("value", [None, "", "development", "test"])
def test_admin_commands_accept_the_owner_machine_app_env(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", _MIGRATOR)
    if value is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", value)
    assert cli_admin.preflight() == _MIGRATOR


def test_admin_commands_refuse_runtime_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", "postgresql+psycopg://app_migrator:pw@h/db")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://app_api:pw@h/db")
    with pytest.raises(CliAdminError, match="runtime"):
        cli_admin.preflight()
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", "postgresql+psycopg://app_worker:pw@h/db")
    with pytest.raises(CliAdminError, match="app_migrator") as info:
        cli_admin.preflight()
    assert "pw" not in str(info.value)
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", "not a url")
    with pytest.raises(CliAdminError, match="MIGRATOR_DATABASE_URL"):
        cli_admin.preflight()
