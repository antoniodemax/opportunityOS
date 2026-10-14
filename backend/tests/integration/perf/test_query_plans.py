"""NFR-PERF-2 index evidence (P1-T28; ROADMAP Phase 1 exit 9 [L], FR-DISC-4.3): the EXACT SQL the
jobs repository issues, captured at the driver and re-run under ``EXPLAIN (FORMAT JSON)`` as
``app_api`` inside the caller's RLS-scoped transaction, over 10k SYNTHETIC jobs and 100
synthetic users (statistics from ``ANALYZE``). Asserts the intended index is used and no
sequential scan reads ``jobs``.

Known gap (recorded, not hidden): ``approx_total`` for an UNFILTERED list counts every visible
row, which the planner answers with a sequential scan of ``jobs``. That case is a strict xfail
below so it flips to a failure (and gets promoted) once the count is bounded or estimated.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import pytest
from app.jobs import repo
from app.jobs.repo import JobFilters
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction
from sqlalchemy import event
from sqlalchemy.orm import Session

from tests.integration.perf.conftest import SeededDb

Plan = dict[str, Any]


def _scope(user_id: uuid.UUID) -> TenantScope:
    return TenantScope.of(
        RequestContext(
            user_id=user_id,
            role="user",
            session_id=uuid.uuid4(),
            email_verified=True,
            reauth_at=None,
        )
    )


def _nodes(plan: Plan) -> Iterator[Plan]:
    yield plan
    for child in plan.get("Plans", ()):
        yield from _nodes(child)


def explain(
    seeded: SeededDb, user: uuid.UUID, call: Callable[[Session, TenantScope], Any]
) -> list[Plan]:
    """Run ``call`` as app_api, capture every statement touching ``jobs``, EXPLAIN each one."""
    scope = _scope(user)
    factory = seeded.db.factory("app_api")
    captured: list[tuple[str, Any]] = []

    def before(_c: Any, _cur: Any, statement: str, params: Any, _ctx: Any, _many: bool) -> None:
        if " jobs" in statement and statement.lstrip().upper().startswith("SELECT"):
            captured.append((statement, params))

    with scoped_transaction(factory, scope) as session:
        conn = session.connection()
        event.listen(conn, "before_cursor_execute", before)
        try:
            call(session, scope)
        finally:
            event.remove(conn, "before_cursor_execute", before)
        plans = [
            conn.exec_driver_sql("EXPLAIN (FORMAT JSON) " + sql, params).scalar_one()[0]["Plan"]
            for sql, params in captured
        ]
    assert plans, "no jobs statement captured"
    return plans


def seq_scans_on_jobs(plan: Plan) -> list[Plan]:
    return [
        n for n in _nodes(plan) if n["Node Type"] == "Seq Scan" and n.get("Relation Name") == "jobs"
    ]


def indexes(plan: Plan) -> set[str]:
    return {n["Index Name"] for n in _nodes(plan) if "Index Name" in n}


def _page(f: JobFilters, after: tuple[datetime, uuid.UUID] | None = None) -> Callable[..., Any]:
    return lambda s, sc: repo.search_posted(s, sc, f, limit=26, after=after)


def _page_and_count(f: JobFilters) -> Callable[..., Any]:
    def call(s: Session, sc: TenantScope) -> None:
        repo.search_posted(s, sc, f, limit=26, after=None)
        repo.count_filtered(s, sc, f)

    return call


def _assert_indexed(plans: list[Plan], expected_index: str) -> None:
    for plan in plans:
        assert seq_scans_on_jobs(plan) == [], plan
    used = set().union(*(indexes(p) for p in plans))
    assert expected_index in used, (expected_index, used)


def test_seed_is_10k_synthetic_jobs(seeded: SeededDb) -> None:
    rows = seeded.db.run(
        "postgres",
        "SELECT count(*), count(*) FILTER (WHERE source_job_id LIKE 'synthetic-perf-%'), "
        "count(DISTINCT company) FROM public.jobs",
    )
    assert rows == [(10_000, 10_000, 400)]
    assert seeded.db.run("postgres", "SELECT count(*) FROM public.job_user_states") == [(2000,)]


def test_list_posted_order_page_uses_ix_jobs_posted(seeded: SeededDb) -> None:
    _assert_indexed(explain(seeded, seeded.users[0], _page(JobFilters())), "ix_jobs_posted")


def test_keyset_page_deep_in_the_list_uses_ix_jobs_posted(seeded: SeededDb) -> None:
    anchor = seeded.db.run(
        "postgres",
        "SELECT coalesce(posted_at, fetched_at), id FROM public.jobs "
        "ORDER BY coalesce(posted_at, fetched_at) DESC, id DESC OFFSET 5000 LIMIT 1",
    )[0]
    plans = explain(seeded, seeded.users[0], _page(JobFilters(), after=(anchor[0], anchor[1])))
    _assert_indexed(plans, "ix_jobs_posted")


@pytest.mark.parametrize("term", ["kubernetes", "backend engineer", "analyst"])
def test_full_text_search_page_and_count_use_the_gin_index(seeded: SeededDb, term: str) -> None:
    plans = explain(seeded, seeded.users[0], _page_and_count(JobFilters(q=term)))
    _assert_indexed(plans, "ix_jobs_search_tsv")


def test_company_filter_page_and_count_use_ix_jobs_company_lower(seeded: SeededDb) -> None:
    plans = explain(seeded, seeded.users[0], _page_and_count(JobFilters(company="synthetic co 7")))
    _assert_indexed(plans, "ix_jobs_company_lower")


def test_saved_state_filter_drives_from_the_users_state_index(seeded: SeededDb) -> None:
    plans = explain(seeded, seeded.users[3], _page_and_count(JobFilters(state="saved")))
    for plan in plans:
        assert seq_scans_on_jobs(plan) == [], plan
    used = set().union(*(indexes(p) for p in plans))
    assert used & {"ix_job_user_states_saved", "pk_job_user_states"}, used
    assert "pk_jobs" in used, used


def test_dismissed_state_filter_drives_from_the_users_state_index(seeded: SeededDb) -> None:
    plans = explain(seeded, seeded.users[5], _page_and_count(JobFilters(state="dismissed")))
    for plan in plans:
        assert seq_scans_on_jobs(plan) == [], plan
    used = set().union(*(indexes(p) for p in plans))
    assert used & {"ix_job_user_states_dismissed", "pk_job_user_states"}, used


def test_default_list_joins_the_callers_states_by_primary_key(seeded: SeededDb) -> None:
    plans = explain(seeded, seeded.users[1], _page(JobFilters()))
    used = set().union(*(indexes(p) for p in plans))
    assert "pk_job_user_states" in used or "ix_job_user_states_dismissed" in used, used


def test_detail_and_match_lookups_use_primary_keys(seeded: SeededDb) -> None:
    job = seeded.db.run("postgres", "SELECT id FROM public.jobs ORDER BY id LIMIT 1")[0][0]

    def call(s: Session, sc: TenantScope) -> None:
        repo.get_visible_job(s, sc, job)
        repo.cached_matches(s, sc, [job], "fit-1")

    plans = explain(seeded, seeded.users[0], call)
    _assert_indexed(plans, "pk_jobs")


@pytest.mark.xfail(
    strict=True,
    reason="KNOWN GAP (P1-T28): approx_total of an unfiltered list counts all visible jobs with "
    "a Seq Scan on jobs; bound or estimate the count, then promote this test",
)
def test_unfiltered_count_avoids_seq_scan_on_jobs(seeded: SeededDb) -> None:
    plans = explain(seeded, seeded.users[0], lambda s, sc: repo.count_filtered(s, sc, JobFilters()))
    for plan in plans:
        assert seq_scans_on_jobs(plan) == [], plan
