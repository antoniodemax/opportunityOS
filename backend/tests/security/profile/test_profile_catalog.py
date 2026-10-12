"""Profile tables in the catalog (P1-T12; DATABASE_SCHEMA 2.1, 2.3, 4).

Grants are asserted by the privilege matrix and RLS by the tenant registry test; this file
covers what those do not: the TRUNCATE guard, the ``purge_owner`` policy, and the database
CHECKs that back the API validation (URL scheme, salary unit, source values) as ``app_api``.
"""

from __future__ import annotations

import uuid

import pytest
from app.platform.tenancy import scoped_transaction
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import Db, add_user
from tests.security.matrix import scope_for

PROFILE_TABLES = (
    "profiles",
    "profile_skills",
    "profile_experiences",
    "profile_educations",
    "profile_projects",
    "profile_credentials",
    "profile_links",
)


@pytest.mark.db
def test_truncate_guard_and_purge_owner_policy_on_every_profile_table(
    migrator: Connection,
) -> None:
    for table in PROFILE_TABLES:
        enabled = migrator.execute(
            text(
                "SELECT t.tgenabled FROM pg_catalog.pg_trigger t "
                "WHERE t.tgrelid = CAST(:t AS regclass) AND t.tgname = :n"
            ),
            {"t": f"public.{table}", "n": f"{table}_block_truncate"},
        ).scalar_one_or_none()
        assert enabled == "A", table
        roles = migrator.execute(
            text(
                "SELECT roles FROM pg_catalog.pg_policies "
                "WHERE schemaname = 'public' AND tablename = :t AND policyname = :p"
            ),
            {"t": table, "p": f"{table}_purge_owner"},
        ).scalar_one_or_none()
        assert roles == ["purge_owner"], table


@pytest.mark.db
@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO public.profile_links (id, user_id, label, url) "
        "VALUES (:id, :u, 'x', 'javascript:alert(1)')",
        "INSERT INTO public.profile_projects (id, user_id, name, url) "
        "VALUES (:id, :u, 'x', 'ftp://example.com')",
        "INSERT INTO public.profile_skills (id, user_id, name, source) "
        "VALUES (:id, :u, 'x', 'model_output')",
        "INSERT INTO public.profiles (user_id, salary_min) VALUES (:u, 10)",
        "INSERT INTO public.profiles (user_id, salary_currency) VALUES (:u, 'EUR')",
        "INSERT INTO public.profiles (user_id, salary_min, salary_max, salary_currency, "
        "salary_period) VALUES (:u, 10, 5, 'EUR', 'year')",
        "INSERT INTO public.profiles (user_id, work_arrangements) VALUES (:u, '{remote}')",
        "INSERT INTO public.profile_experiences (id, user_id, title, company, start_date, "
        "end_date) VALUES (:id, :u, 't', 'c', '2021-01-01', '2020-01-01')",
    ],
)
def test_database_checks_reject_invalid_rows_as_app_api(db: Db, sql: str) -> None:
    uid, _ = add_user(db)
    with (
        pytest.raises(IntegrityError),
        scoped_transaction(db.factory("app_api"), scope_for(uid)) as session,
    ):
        session.execute(text(sql), {"id": uuid.uuid4(), "u": uid})


@pytest.mark.db
def test_app_api_cannot_write_another_users_profile_row(db: Db) -> None:
    """WITH CHECK: a row for user A cannot be inserted under user B's context."""
    owner, _ = add_user(db)
    other, _ = add_user(db)
    with (
        pytest.raises(Exception, match="row-level security"),
        scoped_transaction(db.factory("app_api"), scope_for(other)) as session,
    ):
        session.execute(text("INSERT INTO public.profiles (user_id) VALUES (:u)"), {"u": owner})
