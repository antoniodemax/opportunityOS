"""LOCAL latency baseline (P1-T28; NFR-PERF-1/2, ROADMAP Phase 1 exit 9 [L] analogue only).

NOT RUN by default (``perf`` marker; set ``RUN_PERF=1``): wall-clock timings depend on the
machine, so this is evidence for docs/perf/phase1-local-baseline.md, never a CI gate. It is
NOT the staging load test (100 concurrent users, ROADMAP exit 9 [S]), which is BLOCKED on B-02.

Method: the real app (identity, RLS, per-user limiter hit, matching) in-process through the
ASGI test client against a SCRATCH database seeded with 10k SYNTHETIC jobs and 100 synthetic
users. The per-user R-READ/R-SEARCH ceilings are raised so the run is not throttled (the limiter
round trip itself still runs on every request). Sequential phase: N requests per endpoint after
a warm-up; concurrent phase: 10 signed-in clients in threads. Results are printed and, with
``PERF_OUT=<path>``, written as JSON.
"""

from __future__ import annotations

import json
import os
import statistics
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
from app.platform import userlimits
from fastapi.testclient import TestClient

from tests.integration.identity.conftest import IdentityEnv, headers
from tests.integration.jobs.test_jobs_api import API, _signed_in
from tests.integration.perf import seed

pytestmark = [
    pytest.mark.perf,
    pytest.mark.skipif(
        os.environ.get("RUN_PERF") != "1",
        reason="NOT RUN: local timing baseline; set RUN_PERF=1 (evidence only, not a CI gate)",
    ),
]

N = int(os.environ.get("PERF_N", "200"))
READ_P95_MS = 300.0  # NFR-PERF-1
SEARCH_P95_MS = 500.0  # NFR-PERF-2
UNLIMITED = 10**9


def _stats(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    q = statistics.quantiles(ordered, n=100, method="inclusive")
    return {
        "n": len(ordered),
        "p50_ms": round(q[49], 2),
        "p95_ms": round(q[94], 2),
        "max_ms": round(ordered[-1], 2),
        "mean_ms": round(statistics.fmean(ordered), 2),
    }


def _timed(client: TestClient, url: str, out: list[float]) -> dict[str, Any]:
    started = time.perf_counter()
    r = client.get(url)
    out.append((time.perf_counter() - started) * 1000)
    assert r.status_code == 200, (url, r.status_code, r.text[:200])
    body: dict[str, Any] = r.json()
    return body


def _run(client: TestClient, urls: list[str]) -> list[float]:
    for url in urls[:5]:  # warm-up (not recorded)
        client.get(url)
    samples: list[float] = []
    for url in urls:
        _timed(client, url, samples)
    return samples


def _setup_profile(client: TestClient, csrf: str) -> None:
    for name in ("Python", "SQL", "Kubernetes", "React"):
        r = client.post("/api/v1/me/profile/skills", json={"name": name}, headers=headers(csrf))
        assert r.status_code == 201, r.text
    r = client.patch(
        "/api/v1/me/profile",
        json={"work_arrangements": ["worldwide_remote"], "role_preferences": ["Backend"]},
        headers=headers(csrf),
    )
    assert r.status_code == 200, r.text


def test_local_latency_baseline(ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    seed.seed_all(ienv.db)
    monkeypatch.setattr(userlimits, "READ", userlimits.UserLimit("read", UNLIMITED, 60))
    monkeypatch.setattr(userlimits, "SEARCH", userlimits.UserLimit("search", UNLIMITED, 60))
    job_ids = [
        str(r[0])
        for r in ienv.db.run(
            "postgres",
            "SELECT id FROM public.jobs ORDER BY coalesce(posted_at, fetched_at) DESC LIMIT :n",
            n=2 * N + 10,
        )
    ]
    results: dict[str, dict[str, float]] = {}
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "perf-main@example.test")
        _setup_profile(client, csrf)

        results["list_first_page"] = _stats(_run(client, [f"{API}?limit=25"] * N))

        keyset: list[float] = []
        cursor: str | None = None
        for _ in range(N):
            url = f"{API}?limit=25" + (f"&cursor={cursor}" if cursor else "")
            cursor = _timed(client, url, keyset)["next_cursor"]
            assert cursor, "ran out of pages"
        results["list_keyset_walk"] = _stats(keyset)

        terms = [seed.SEARCH_TERMS[i % len(seed.SEARCH_TERMS)] for i in range(N)]
        results["search_q"] = _stats(_run(client, [f"{API}?limit=25&q={t}" for t in terms]))
        results["search_filtered"] = _stats(
            _run(
                client,
                [
                    f"{API}?limit=25&q={terms[i]}&company=Synthetic%20Co%20{i % 400}"
                    f"&work_arrangement=worldwide_remote&has_salary=true"
                    for i in range(N)
                ],
            )
        )
        results["search_country_filter"] = _stats(
            _run(client, [f"{API}?limit=25&country=KE&posted_within_days=30"] * N)
        )
        detail_ids, match_ids = job_ids[:N], job_ids[N : 2 * N]
        results["detail_cold_match"] = _stats(_run(client, [f"{API}/{j}" for j in detail_ids]))
        results["match_cold"] = _stats(_run(client, [f"{API}/{j}/match" for j in match_ids]))
        results["match_cached"] = _stats(_run(client, [f"{API}/{j}/match" for j in match_ids]))
        fit_n = max(10, N // 10)
        results["list_fit_desc"] = _stats(_run(client, [f"{API}?limit=25&sort=fit_desc"] * fit_n))

    results["concurrent10_list_and_search"] = _concurrent(ienv, clients=10, per_client=N // 10)

    report = json.dumps(results, indent=2)
    print("\nLOCAL latency baseline (ms; synthetic 10k jobs):\n" + report)  # noqa: T201
    if out := os.environ.get("PERF_OUT"):
        Path(out).write_text(report + "\n", encoding="utf-8")

    for name in ("list_first_page", "list_keyset_walk", "detail_cold_match", "match_cold"):
        assert results[name]["p95_ms"] < READ_P95_MS, (name, results[name])
    for name in ("search_q", "search_filtered", "search_country_filter"):
        assert results[name]["p95_ms"] < SEARCH_P95_MS, (name, results[name])


def _concurrent(ienv: IdentityEnv, *, clients: int, per_client: int) -> dict[str, float]:
    samples: list[float] = []
    lock = threading.Lock()
    errors: list[BaseException] = []
    barrier = threading.Barrier(clients)

    def worker(c: TestClient, idx: int) -> None:
        local: list[float] = []
        try:
            barrier.wait()
            for k in range(per_client):
                term = seed.SEARCH_TERMS[(idx + k) % len(seed.SEARCH_TERMS)]
                url = f"{API}?limit=25" if k % 2 else f"{API}?limit=25&q={term}"
                _timed(c, url, local)
        except BaseException as exc:  # surfaced below
            errors.append(exc)
        with lock:
            samples.extend(local)

    # ExitStack closes every client (and its portal thread) even if a sign-in or worker fails.
    with ExitStack() as stack:
        signed = [stack.enter_context(ienv.client()) for _ in range(clients)]
        for i, c in enumerate(signed):
            _signed_in(ienv, c, f"perf-c{i}@example.test")
        threads = [threading.Thread(target=worker, args=(c, idx)) for idx, c in enumerate(signed)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert not errors, errors
    return _stats(samples)
