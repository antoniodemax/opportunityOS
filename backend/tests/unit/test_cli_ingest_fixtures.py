"""`python -m app.cli ingest-fixtures` is development/test only (no DB needed to refuse)."""

from __future__ import annotations

from pathlib import Path

import pytest
from app import cli
from sqlalchemy import create_engine


@pytest.mark.parametrize("flags", [[], ["--hold"], ["--release"]])
@pytest.mark.parametrize("env", ["staging", "production", ""])
def test_ingest_fixtures_refuses_outside_dev_and_test(
    env: str, flags: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APP_ENV", env)
    # A URL is set so the refusal cannot be a "missing MIGRATOR_DATABASE_URL" side effect.
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", "postgresql+psycopg://u@127.0.0.1:1/none")

    def no_engine() -> None:
        raise AssertionError("must refuse before connecting")

    monkeypatch.setattr(cli, "_engine", no_engine)
    assert cli.main(["ingest-fixtures", *flags]) == 2
    err = capsys.readouterr().err
    assert "APP_ENV=development or APP_ENV=test" in err
    assert "postgresql" not in err


def test_ingest_fixtures_function_refuses_in_staging(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    engine = create_engine("postgresql+psycopg://u@127.0.0.1:1/none")
    with pytest.raises(cli.CliError, match="development or APP_ENV=test"):
        cli.ingest_fixtures(engine, fixtures_dir=tmp_path)


def test_release_refuses_in_staging(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    engine = create_engine("postgresql+psycopg://u@127.0.0.1:1/none")
    with pytest.raises(cli.CliError, match="development or APP_ENV=test"):
        cli.release_fixture_hold(engine)
