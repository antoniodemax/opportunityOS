# Phase 1 local performance baseline (P1-T28)

**LOCAL DEVELOPER MACHINE, NOT STAGING.** This is the ROADMAP Phase 1 exit 9 **[L]** analogue only. It is NOT the staging load-test evidence that NFR-PERF-1/2 and exit 9 **[S]** require (100 concurrent users on staging). That remains **BLOCKED-ON-OWNER B-02** because no staging environment exists.

Date: 2026-10-13. Data: **synthetic only** (10,000 generated jobs, 100 generated users). No real job, company or personal data was used.

## Machine and stack

| Item | Value |
|---|---|
| CPU | Intel Core i7-10610U @ 1.80 GHz, 8 logical CPUs (laptop) |
| RAM | 15 GiB (about 6 GiB available during the run; other agents and a dev stack were running) |
| Postgres | 17.11 (Docker `postgres:17.11-bookworm`, 127.0.0.1:55432), shared with the running dev stack |
| API | in-process FastAPI app through the ASGI test client (`fastapi.testclient`), Python 3.12, one process, pool 5+5 |
| Database | a pytest SCRATCH database (`oos_t_*`), created, migrated to head and dropped by the harness. The dev `opportunity` database was never touched |

## Method

- Seeding (`backend/tests/integration/perf/seed.py`, test-only). One set-based `INSERT ... SELECT generate_series` as `app_worker` creates 10,000 jobs on the Jobicy source row. Every row is labelled: `source_job_id`/`dedup_key` start with `synthetic-perf-`, and the description text says `SYNTHETIC PERF FIXTURE`. The data covers 400 companies, 16 role titles, all 6 work arrangements, salary on one third of rows and postings spread over about 7 days. Then 100 users (`add_user`) are added with 10 saved and 10 dismissed jobs each, followed by `VACUUM (ANALYZE)` on `jobs` (`ANALYZE` on the other tables). The vacuum flushes the GIN `fastupdate` pending list: 310 pages and 3,750 entries right after the bulk insert, 0 after. Without it, the full-text plans flipped between bitmap and seq scan depending on whether autovacuum had already run, which failed about 1 run in 3. With it, the plan module passed 5 of 5 repeat runs.
- Query plans (`backend/tests/integration/perf/test_query_plans.py`, part of the DB suite). The EXACT SQL the jobs repository issues is captured at the driver (`before_cursor_execute`). Each statement is re-run as `EXPLAIN (FORMAT JSON)` as `app_api`, inside the caller's RLS-scoped transaction and with the same bind parameters. The tests assert the intended index is used and no `Seq Scan` reads `jobs`.
- Timings (`backend/tests/integration/perf/test_latency_baseline.py`, marker `perf`). This test is NOT RUN unless `RUN_PERF=1`, so it never gates CI. It drives the real app: session auth, CSRF, RLS, the per-user limiter round trip on every request and matching. The R-READ/R-SEARCH ceilings are raised so the run is not throttled, but the limiter DB hit still runs. Each endpoint gets 5 warm-up requests, then 200 measured requests in sequence, timed client-side with `perf_counter`. A second phase runs 10 signed-in clients in threads, 20 requests each, mixing list and search. The test asserts p95 < 300 ms (read) and < 500 ms (search) for the sequential phase only.

Command:

```
cd backend && REQUIRE_DB_TESTS=1 RUN_PERF=1 PERF_OUT=<file.json> \
  TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres \
  uv run --env-file ../.env pytest -q -s tests/integration/perf/test_latency_baseline.py
```

Result: `1 passed in 82.27s`.

## Results (ms, client-side wall clock, single run)

| Scenario | n | p50 | p95 | max | Target (p95) | Verdict |
|---|---|---|---|---|---|---|
| `GET /jobs?limit=25` (first page) | 200 | 32.4 | 38.8 | 86.9 | < 300 (NFR-PERF-1) | meets (local) |
| `GET /jobs` keyset walk, 200 consecutive pages (5,000 jobs) | 200 | 49.0 | 59.2 | 120.9 | < 300 | meets (local) |
| `GET /jobs?q=<term>` full-text search | 200 | 35.6 | 54.8 | 148.5 | < 500 (NFR-PERF-2) | meets (local) |
| `GET /jobs?q=&company=&work_arrangement=&has_salary=` | 200 | 32.9 | 52.8 | 69.4 | < 500 | meets (local) |
| `GET /jobs?country=KE&posted_within_days=30` | 200 | 44.1 | 79.8 | 113.1 | < 500 | meets (local) |
| `GET /jobs/{id}` (detail, match computed and cached) | 200 | 19.2 | 33.4 | 117.1 | < 300 | meets (local) |
| `GET /jobs/{id}/match` (cold cache) | 200 | 18.1 | 23.1 | 29.3 | < 300 | meets (local) |
| `GET /jobs/{id}/match` (cached) | 200 | 18.6 | 27.4 | 77.8 | < 300 | meets (local) |
| `GET /jobs?sort=fit_desc` (ranks 500 candidates) | 20 | 94.2 | 175.1 | 188.9 | n/a (reported only) | |
| 10 concurrent clients, list + search mix | 200 | 331.0 | **525.8** | 743.2 | no local target (NFR is 100 users on staging) | **risk, see below** |

Database time is a small share of each request. `EXPLAIN ANALYZE` for the first list page took 0.35 ms after the fix below, and the unfiltered `approx_total` count took 8.6 ms (sequential scan). Search took 0.37 ms for the page and 2.8 ms for the count. Most of the ~33 ms per list request is application overhead: two transactions (the limiter, then the scoped request), RLS `set_config`, match loading and computing for 25 items, and JSON encoding.

## Query-plan evidence (NFR-PERF-2 "EXPLAIN check in test")

`tests/integration/perf/test_query_plans.py` gives 11 passed and 1 strict xfail, run in the DB suite.

| Query (exact repository SQL) | Index used | Seq Scan on `jobs`? |
|---|---|---|
| list page, posted order | `ix_jobs_posted` (index scan under LIMIT) | no |
| keyset page 5,000 rows deep | `ix_jobs_posted` | no |
| full-text `q` page + count (3 terms) | `ix_jobs_search_tsv` (GIN) | no |
| company filter page + count | `ix_jobs_company_lower` | no |
| saved / dismissed state filter page + count | `pk_job_user_states` or the partial state index, then `pk_jobs` | no |
| default list: caller's states | `pk_job_user_states` | no |
| detail + match cache lookup | `pk_jobs`, `pk_match_results` | no |
| **unfiltered `approx_total` count** | none | **yes (KNOWN GAP, strict xfail)** |

**Fix made by this task (`backend/app/jobs/repo.py`).** The default `state=hidden_dismissed` filter was written as `LEFT JOIN job_user_states ... WHERE job_user_states.dismissed_at IS NULL`. The planner estimated about 50 of 10,000 rows for it, so it chose a seq scan of `jobs` plus a top-N sort: 41 ms execution, and the cost grows with the table. The filter is now an owned anti-join on an aliased `job_user_states`: `NOT EXISTS (... user_id = <caller> AND job_id = jobs.id AND dismissed_at IS NOT NULL)`. The result set is the same. The plan now walks `ix_jobs_posted` under the LIMIT: 0.5 ms. The existing jobs API tests (save, dismiss, restore and state filters) still pass.

## Frontend budget (NFR-PERF-3.2)

`npm run size` (after `npm run build`): `PASS: initial JS 106.24 kB gzip, budget 200 kB` (`/assets/index-DRs2jZ33.js`). The size can move as other agents change `src/`.

LCP (NFR-PERF-3.1, Lighthouse CI mobile, median of 3): **NOT RUN**. Lighthouse CI (pinned `@lhci/cli`) is a D-002 dev dependency, PROPOSED with owner approval pending (B-10). BLOCKED.

## Not done, blocked and risks

- **Staging load test (exit 9 [S], NFR-PERF-1/2 as written):** BLOCKED-ON-OWNER B-02 (no staging).
- **`locust` 100 users for 2 minutes against Compose (T28 Verify):** NOT RUN. `locust` is a D-002 dev dependency, PROPOSED with owner approval pending (B-10), and is not installed. The in-process thread phase above is not a substitute.
- **Concurrency risk.** With 10 concurrent clients in one in-process API, p95 was 526 ms and mean 345 ms. Throughput (about 29 req/s) matched the sequential rate, which suggests one process is CPU-bound at about 30 list/search req/s. 100 concurrent users without think time would exceed the 300/500 ms targets on a single worker process like this one. Before RG5, measure with real uvicorn workers and decide the worker count. Then reduce per-request overhead: one transaction instead of limiter plus request, and a bounded or estimated `approx_total`.
- **Unfiltered `approx_total`** is an exact `count(*)` over all visible jobs (seq scan, 8.6 ms at 10k rows, linear growth). API_SPEC 1.6 allows an estimate. This is tracked by the strict xfail `test_unfiltered_count_avoids_seq_scan_on_jobs`.
- **`fit_desc`** recomputes up to 500 matches without caching them: p95 175 ms locally for a profile with 4 skills. It grows with profile size and filters.
- The numbers come from one run on a shared, busy laptop. Re-run to compare and do not treat them as stable.
