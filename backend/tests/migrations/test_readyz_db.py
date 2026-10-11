"""/readyz against real databases (P1-T03 acceptance 4; API_SPEC EP-OPS-02).

ok only when the database is reachable as app_api AND alembic_version equals the shipped head;
not_ready (503, body only) for an empty database, a database downgraded to base and a
database at an unknown revision.
"""

from __future__ import annotations

import pytest
from alembic import command
from fastapi.testclient import TestClient

from tests.conftest import DbCluster, alembic_cfg
from tests.migrations.conftest import connect


def _readyz(monkeypatch: pytest.MonkeyPatch, url: str) -> tuple[int, dict[str, str]]:
    from app.main import create_app

    monkeypatch.setenv("DATABASE_URL", url)
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        response = client.get("/readyz")
    return response.status_code, response.json()


def test_readyz_ok_at_head(
    db_cluster: DbCluster, migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _readyz(monkeypatch, db_cluster.url("app_api", migrated_db)) == (200, {"status": "ok"})


def test_readyz_not_ready_on_empty_database(
    db_cluster: DbCluster, scratch_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _readyz(monkeypatch, db_cluster.url("app_api", scratch_db)) == (
        503,
        {"status": "not_ready"},
    )


def test_readyz_not_ready_after_downgrade_base(
    db_cluster: DbCluster, migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    command.downgrade(alembic_cfg(db_cluster, migrated_db), "base")
    assert _readyz(monkeypatch, db_cluster.url("app_api", migrated_db))[0] == 503


def test_readyz_not_ready_on_unknown_revision(
    db_cluster: DbCluster, migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with connect(db_cluster, "app_migrator", migrated_db) as conn, conn.begin():
        conn.exec_driver_sql("UPDATE alembic_version SET version_num = '9999_future'")
    assert _readyz(monkeypatch, db_cluster.url("app_api", migrated_db))[0] == 503


def test_readyz_not_ready_with_wrong_password(
    db_cluster: DbCluster, migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.engine import make_url

    url = make_url(db_cluster.url("app_api", migrated_db)).set(password="wrong-pw-marker")
    status, body = _readyz(monkeypatch, url.render_as_string(False))
    assert (status, body) == (503, {"status": "not_ready"})
