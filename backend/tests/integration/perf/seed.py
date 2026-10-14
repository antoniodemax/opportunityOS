"""SYNTHETIC performance fixtures (P1-T28). TEST-ONLY: writes ONLY into a pytest scratch database.

Everything here is generated, deterministic, and labelled: every job has ``source_job_id`` /
``dedup_key`` starting with ``synthetic-perf-`` and the description says "SYNTHETIC PERF
FIXTURE". No real job, company or person data is used. Jobs are inserted by ``app_worker`` (the
role that writes jobs in production) with one set-based ``INSERT ... SELECT generate_series``;
the per-user saved/dismissed states are written by ``app_migrator`` under each user's RLS
context. ``ANALYZE`` runs afterwards so the planner sees realistic statistics.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import text

from tests.integration.conftest import Db, add_user

JOBICY_SOURCE_ID: Final = "0b6f3f0e-6a8e-4c39-9b8e-2f1f6e0a5c01"
PREFIX: Final = "synthetic-perf-"
COMPANIES: Final = 400  # "Synthetic Co 0" .. "Synthetic Co 399" (~25 jobs each at 10k)
SEARCH_TERMS: Final = ("kubernetes", "backend", "react", "analyst", "golang")

# Title and description vocabulary (generic words only).
_ROLES = (
    "Backend Engineer", "Frontend Engineer", "Data Analyst", "Platform Engineer",
    "Product Designer", "Site Reliability Engineer", "Mobile Developer", "QA Engineer",
    "Security Engineer", "Machine Learning Engineer", "Technical Writer", "Support Engineer",
    "Data Engineer", "Engineering Manager", "DevOps Engineer", "Fullstack Developer",
)  # fmt: skip
_SKILLS = (
    "python", "sql", "react", "typescript", "kubernetes", "golang", "postgres", "aws",
    "terraform", "rust", "java", "kotlin", "swift", "graphql", "docker", "linux",
)  # fmt: skip
_ARRANGEMENTS = (
    "worldwide_remote", "country_remote", "remote_region_unstated", "hybrid", "onsite", "unknown",
)  # fmt: skip
_COUNTRIES = ("US", "KE", "DE", "GB", "IN", "BR", "NG", "CA")


def _arr(values: tuple[str, ...]) -> str:
    return "ARRAY[" + ", ".join(f"'{v}'" for v in values) + "]::text[]"


_INSERT_JOBS = f"""
INSERT INTO public.jobs (
  id, source_id, source_job_id, title, company, locations, work_arrangement,
  country_restrictions, seniority, employment_type, salary_min, salary_max, salary_currency,
  salary_period, description_sanitized, description_text, canonical_url, posted_at, fetched_at,
  last_seen_at, raw_hash, dedup_key
)
SELECT
  gen_random_uuid(),
  CAST(:source_id AS uuid),
  '{PREFIX}' || g,
  r.roles[1 + g % 16] || CASE WHEN g % 3 = 0 THEN ' (Senior)' ELSE '' END,
  'Synthetic Co ' || (g % {COMPANIES}),
  CASE WHEN g % 6 IN (1, 3, 4)
    THEN jsonb_build_array(jsonb_build_object(
      'raw', 'Synthetic City ' || (g % 50), 'country_code', r.countries[1 + g % 8]))
    ELSE '[]'::jsonb END,
  r.arrangements[1 + g % 6],
  CASE WHEN g % 6 = 1 THEN ARRAY[r.countries[1 + g % 8]]::char(2)[] ELSE NULL END,
  (ARRAY['junior', 'mid', 'senior', NULL])[1 + g % 4],
  'full_time',
  CASE WHEN g % 3 = 0 THEN 40000 + (g % 50) * 1000 END,
  CASE WHEN g % 3 = 0 THEN 90000 + (g % 50) * 1000 END,
  CASE WHEN g % 3 = 0 THEN 'USD' END,
  CASE WHEN g % 3 = 0 THEN 'year' END,
  jsonb_build_array(jsonb_build_object('type', 'paragraph', 'children',
    jsonb_build_array(jsonb_build_object('type', 'text', 'text',
      'SYNTHETIC PERF FIXTURE ' || g)))),
  'SYNTHETIC PERF FIXTURE job ' || g || '. Skills: ' || r.skills[1 + g % 16] || ', '
    || r.skills[1 + (g / 16) % 16] || ', ' || r.skills[1 + (g / 7) % 16]
    || '. We build reliable systems with small teams and clear ownership. '
    || repeat('Synthetic filler sentence about the role and team. ', 1 + g % 8),
  'https://jobicy.com/jobs/{PREFIX}' || g,
  now() - make_interval(mins => g),
  now() - make_interval(mins => g),
  now(),
  sha256(convert_to('{PREFIX}' || g, 'UTF8')),
  '{PREFIX}' || g
FROM generate_series(1, :count) AS g,
  (SELECT {_arr(_ROLES)} AS roles, {_arr(_SKILLS)} AS skills,
          {_arr(_ARRANGEMENTS)} AS arrangements, {_arr(_COUNTRIES)} AS countries) AS r
"""


def enable_source(db: Db) -> None:
    """Owner CLI path (app_migrator): complete the register entry and enable it."""
    db.run(
        "app_migrator",
        "UPDATE public.sources SET owner_decision = 'approved', terms_reviewed_on = "
        "DATE '2026-10-12', owner_decision_on = DATE '2026-10-12', enabled = true, "
        "last_success_at = now() WHERE key = 'jobicy'",
    )


def seed_jobs(db: Db, count: int = 10_000) -> None:
    enable_source(db)
    db.run("app_worker", _INSERT_JOBS, source_id=JOBICY_SOURCE_ID, count=count)


def seed_states(db: Db, user_id: uuid.UUID, *, saved: int, dismissed: int, offset: int) -> None:
    """``saved`` + ``dismissed`` state rows for one user over a slice of the synthetic jobs."""
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
        conn.execute(
            text(
                "INSERT INTO public.job_user_states (user_id, job_id, saved_at, dismissed_at) "
                "SELECT :u, j.id, CASE WHEN j.n <= :saved THEN now() END, "
                "CASE WHEN j.n > :saved THEN now() END FROM ("
                "  SELECT id, row_number() OVER (ORDER BY source_job_id) AS n FROM public.jobs "
                "  WHERE source_job_id LIKE 'synthetic-perf-%' "
                "  ORDER BY source_job_id OFFSET :off LIMIT :total) j"
            ),
            {"u": user_id, "saved": saved, "off": offset, "total": saved + dismissed},
        )


def seed_users(db: Db, users: int = 100, *, states_each: int = 20) -> list[uuid.UUID]:
    """``users`` synthetic verified users, each with some saved and dismissed jobs."""
    out: list[uuid.UUID] = []
    for i in range(users):
        uid, _ = add_user(db, email=f"perf-user-{i}@example.test", verified=True)
        seed_states(db, uid, saved=states_each // 2, dismissed=states_each // 2, offset=i * 37)
        out.append(uid)
    return out


def analyze(db: Db) -> None:
    """VACUUM (not just ANALYZE) jobs: a bulk insert leaves the new ``search_tsv`` entries in the
    GIN pending list (fastupdate) until autovacuum flushes it, and its size enters the planner's
    cost, so plans flipped between bitmap and seq scan depending on autovacuum timing. VACUUM
    flushes it: the steady state an incrementally ingested table reaches."""
    db.admin(
        "VACUUM (ANALYZE) public.jobs",
        "ANALYZE public.job_user_states",
        "ANALYZE public.sources",
        "ANALYZE public.job_tombstones",
        "ANALYZE public.match_results",
    )


def seed_all(db: Db, *, jobs: int = 10_000, users: int = 100) -> list[uuid.UUID]:
    seed_jobs(db, jobs)
    ids = seed_users(db, users)
    analyze(db)
    return ids
