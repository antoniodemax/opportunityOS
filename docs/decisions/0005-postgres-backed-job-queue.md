# ADR 0005: Worker queue (Postgres-backed jobs)

Date: 2026-10-11 · Status: Accepted (review date 2026-10-11; reviewers: independent fresh-context review agents; owner spot-check pending)
Serves: FR-SRC-3, NFR-REL-3, C-2, NFR-COST-1.

## Context
Needs: scheduled ingestion, email sending, account deletion, later parsing and drafting; retries with backoff and jitter, dead-lettering, idempotency, restart safety, admin visibility. Scale: hundreds of users, tens of thousands of jobs (A-4). No budget for extra services.

## Decision
A `background_jobs` table claimed with `SELECT ... FOR UPDATE SKIP LOCKED` inside an `UPDATE ... RETURNING` (PostgreSQL's SELECT documentation describes SKIP LOCKED as suitable for queue-like tables with multiple consumers, noting it gives an inconsistent view and is not for general use). Visibility timeout through `locked_until`; `attempts`/`max_attempts` with exponential backoff and full jitter; dead jobs listed for admins; `last_error` stores exception class and stable code only; `dedupe_key` partial unique index for idempotent enqueueing; the worker loop also runs the system maintenance schedule (retention, auth purge, rate-limit purge, the deletion SLA monitor) INLINE on a fixed interval, calling worker-executable definer functions directly rather than enqueueing jobs, because `app_worker` holds no `INSERT` on `background_jobs` (amended 2026-10-12, P1-T07 follow-up; DATABASE_SCHEMA 2.1, 6.1). The worker supports `--once` (drain and exit) for hosts that only provide scheduled one-shot runs.

## Consequences
- No additional infrastructure; enqueue is transactional with business writes (an email is enqueued in the same transaction that creates the token).
- Throughput and latency bounded by Postgres polling; mitigate with short poll intervals and `LISTEN/NOTIFY` only if measured as needed.
- Queue load competes with the primary DB; keep payloads small and purge terminal rows.
- Handlers must be idempotent and tolerate duplicate delivery.
- Revisit (new ADR) only on measured bottleneck: e.g., sustained queue lag alerts with DB headroom exhausted.

## Alternatives rejected
Redis with RQ/Celery or a cloud queue: extra service, cost and secrets before need is demonstrated.
