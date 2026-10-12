"""``auth_failure_events`` write path (DATABASE_SCHEMA 2.1, 6.2; SEC-DB-09).

app_api may INSERT only (id, event, key_hash, request_id); ``occurred_at`` always comes from the
database default, so a caller cannot back- or future-date a row to dodge the 7-day retention.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import Db

pytestmark = pytest.mark.sec("SEC-DB-09")


def test_api_inserts_with_database_clock(db: Db) -> None:
    db.run(
        "app_api",
        "INSERT INTO public.auth_failure_events (id, event, key_hash, request_id) "
        "VALUES (gen_random_uuid(), 'login_failed', sha256('k'), '01JABCDEFGHJKMNP')",
    )
    rows = db.run(
        "app_worker",
        "SELECT clock_timestamp() - occurred_at < interval '1 minute' "
        "FROM public.auth_failure_events",
    )
    assert rows == [(True,)]


@pytest.mark.parametrize("when", ["now() - interval '30 days'", "now() + interval '30 days'"])
def test_api_cannot_set_occurred_at(db: Db, when: str) -> None:
    with pytest.raises(DBAPIError) as info:
        db.run(
            "app_api",
            "INSERT INTO public.auth_failure_events (id, occurred_at, event, key_hash) "
            f"VALUES (gen_random_uuid(), {when}, 'login_failed', sha256('k'))",
        )
    assert getattr(info.value.orig, "sqlstate", None) == "42501"
    assert db.run("app_worker", "SELECT count(*) FROM public.auth_failure_events") == [(0,)]
