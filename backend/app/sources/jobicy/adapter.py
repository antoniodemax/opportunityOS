"""Jobicy public Jobs API adapter (P1-T16; INTEGRATIONS.md B1; docs/sources/jobicy.md).

Fixtures only: live ingestion is not authorized (D-001, B-03). This module performs no I/O of
its own; it receives an `HttpGetter` (a `SafeHttpClient` bound to `ALLOWED_HOSTS`) and only
ever calls `get` on the two documented endpoints. No POST, no apply endpoint, no key.

Pass rules (register): at most one pass per `MIN_PASS_INTERVAL_S`; cursor pages followed
sequentially; at most `max_pages` pages per pass (exceeding it ends the pass as `partial`);
HTTP 400 on a continuation page restarts traversal once; HTTP 429 ends the pass as
`deferred`, honouring Retry-After (seconds or HTTP date) or, without it, an exponential
backoff with full jitter and a cap; 5xx, transport errors and envelope drift end it as
`failed`. A non-`complete` pass is never used to mark jobs missing (FR-DISC-3).

ASSUMED (not in the documented field list; verify against a live response once B-03 is
granted): the cursor query parameter `cursor`, the envelope field `nextCursor`, the
`/status` response shape `{"jobs": [{"id", "status"}]}` and the `pubDate` format (ISO 8601;
naive values are read as UTC).
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import random
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any

from app.sources.adapter import (
    HttpGetter,
    NormalizedJob,
    PassResult,
    QuarantineError,
    SalaryPeriod,
    SourceHealth,
    dedup_key,
    safe_https_url,
    url_host,
)
from app.sources.jobicy.geo import classify_geo
from app.sources.safe_http import Resolver, SafeHttpClient, SafeHttpError, system_resolver
from app.sources.sanitize import sanitize_html, to_plain_text

SOURCE_KEY = "jobicy"
ADAPTER_VERSION = "jobicy-1"
API_URL = "https://jobicy.com/api/v2/remote-jobs"
STATUS_URL = "https://jobicy.com/api/v2/remote-jobs/status"
ALLOWED_HOSTS = frozenset({"jobicy.com"})  # fetch allowlist (register `allowed_hosts`)
LISTING_HOSTS = frozenset({"jobicy.com"})  # stored URL allowlist (register `listing_hosts`, N-4)
ATTRIBUTION_TEXT = "Jobs provided by Jobicy"
LICENSE_NOTE = (
    "Jobicy: credit + link to the canonical Jobicy listing; no logos; raw HTML not stored"
)

PAGE_SIZE = 200  # documented max and default
MIN_PASS_INTERVAL_S = 3600  # "no more than once per hour"
MIN_STATUS_INTERVAL_S = 3600  # status sync "hourly or less often"
# The feed holds only the last 7 days. 25 pages x 200 = 5,000 jobs per pass, well above the
# weekly volume suggested by the 2026-10-11 sample; reaching the cap ends the pass `partial`.
MAX_PAGES_PER_PASS = 25
STATUS_BATCH_MAX = 100
BACKOFF_BASE_S = 300.0
BACKOFF_CAP_S = 6 * 3600.0
RETRY_AFTER_CAP_S = 24 * 3600.0
MAX_CURSOR_CHARS = 512

MAX_TITLE = 300
MAX_COMPANY = 200
MAX_EXCERPT = 1_000
MAX_CATEGORY = 100
MAX_SALARY = Decimal("9999999999.99")  # numeric(12,2)
_ID_RE = re.compile(r"^[1-9][0-9]{0,19}$")
_CURSOR_RE = re.compile(r"^[A-Za-z0-9._~+/=-]+$")
_PERIODS: dict[str, SalaryPeriod] = {
    "year": "year", "yearly": "year", "annual": "year", "annually": "year", "per year": "year",
    "month": "month", "monthly": "month", "week": "week", "weekly": "week",
    "day": "day", "daily": "day", "hour": "hour", "hourly": "hour",
}  # fmt: skip


def make_http_client(*, resolver: Resolver = system_resolver) -> SafeHttpClient:
    """The only client the Jobicy adapter should be given: bound to `ALLOWED_HOSTS`."""
    return SafeHttpClient(ALLOWED_HOSTS, resolver=resolver)


def backoff_delay(attempt: int, rng: random.Random) -> float:
    """Exponential backoff with full jitter in [ceiling/2, ceiling], ceiling capped."""
    ceiling = min(BACKOFF_CAP_S, BACKOFF_BASE_S * math.pow(2, max(attempt, 0)))
    return rng.uniform(ceiling / 2, ceiling)


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Retry-After as delta-seconds or HTTP date; None when absent, invalid, or not future."""
    if not value or not value.strip():
        return None
    text = value.strip()
    if text.isdigit():
        seconds = float(int(text))
    else:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - now).total_seconds()
    if seconds <= 0:
        return None
    return min(seconds, RETRY_AFTER_CAP_S)


@dataclass(frozen=True, slots=True)
class StatusResult:
    statuses: dict[str, str]  # id -> active | closed | unknown
    deferred: bool = False
    rate_limited: bool = False
    retry_after_s: float | None = None
    error: str | None = None


def _sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")


def _optional_text(item: Mapping[str, Any], key: str, cap: int) -> str | None:
    """Untrusted string field -> plain text (markup dropped, contacts stripped), capped."""
    value = item.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise QuarantineError("schema_drift", f"{key} is {type(value).__name__}")
    return to_plain_text(html.unescape(value))[:cap].strip() or None


def _required_text(item: Mapping[str, Any], key: str, cap: int) -> str:
    text = _optional_text(item, key, cap)
    if text is None:
        raise QuarantineError("missing_required_field", key)
    return text


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for entry in value:
        if isinstance(entry, str):
            text = to_plain_text(html.unescape(entry))[:MAX_CATEGORY]
            if text and text not in out:
                out.append(text)
    return out


def _amount(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        amount = Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0 or amount > MAX_SALARY:
        return None
    return amount.quantize(Decimal("0.01")).normalize() if amount % 1 else amount.to_integral()


def _salary(
    item: Mapping[str, Any],
) -> tuple[Decimal | None, Decimal | None, str | None, SalaryPeriod | None]:
    currency_raw = item.get("salaryCurrency")
    currency = currency_raw.strip().upper() if isinstance(currency_raw, str) else None
    if currency is None or not re.fullmatch(r"[A-Z]{3}", currency):
        return None, None, None, None
    low, high = _amount(item.get("salaryMin")), _amount(item.get("salaryMax"))
    if low is None and high is None:
        return None, None, None, None
    if low is not None and high is not None and low > high:
        return None, None, None, None
    if (item.get("salaryMin") is not None and low is None) or (
        item.get("salaryMax") is not None and high is None
    ):
        return None, None, None, None  # one side invalid: do not guess from the other
    period_raw = item.get("salaryPeriod")
    period = _PERIODS.get(period_raw.strip().lower()) if isinstance(period_raw, str) else None
    return low, high, currency, period


def _posted_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        when = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(UTC)


def _job_id(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        raise QuarantineError("missing_required_field" if value is None else "schema_drift", "id")
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise QuarantineError("schema_drift", "id")
    if not _ID_RE.match(text):
        raise QuarantineError("schema_drift", "id")
    return text


def _canonical_url(value: Any) -> str:
    if value is None:
        raise QuarantineError("missing_required_field", "url")
    if not isinstance(value, str):
        raise QuarantineError("schema_drift", "url")
    if not value.lower().startswith("https://"):
        raise QuarantineError("canonical_url_not_https")
    try:
        url = safe_https_url(value.strip())
    except ValueError as exc:
        raise QuarantineError("canonical_url_invalid", str(exc)) from exc
    if url_host(url) not in LISTING_HOSTS:
        raise QuarantineError("url_host_not_allowed", url_host(url))
    return url


class JobicyAdapter:
    key = SOURCE_KEY
    adapter_version = ADAPTER_VERSION

    def __init__(
        self, *, rng: random.Random | None = None, max_pages: int = MAX_PAGES_PER_PASS
    ) -> None:
        if not 1 <= max_pages <= 50:
            raise ValueError("max_pages out of range")
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not security
        self._max_pages = max_pages

    # --- fetch --------------------------------------------------------------------------

    def fetch(
        self,
        http: HttpGetter,
        *,
        now: datetime,
        last_pass_at: datetime | None,
        consecutive_deferrals: int = 0,
        on_page: Callable[[], None] | None = None,
    ) -> PassResult:
        """One bounded pass over the cursor pages.

        `on_page` (review M4) is called after every page response so the worker can beat its
        heartbeat during a long pass; it must not raise.

        `now` is the injected clock (the adapter never reads the wall clock). `last_pass_at`
        is the START time of the last ATTEMPTED pass of any outcome (complete, partial,
        deferred, failed); T17 persists it per source and passes it in, so failed or deferred
        passes also count toward the once-per-hour rule. `consecutive_deferrals` (T17
        persists it too) drives the 429 backoff when no Retry-After header is sent.
        """
        if last_pass_at is not None:
            since = (now - last_pass_at).total_seconds()
            if since < MIN_PASS_INTERVAL_S:
                return PassResult("rate_limited", retry_after_s=MIN_PASS_INTERVAL_S - since)

        items: list[Any] = []
        statuses: list[int] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        pages = 0
        restarted = False

        def done(outcome: Any, **extra: Any) -> PassResult:
            return PassResult(
                outcome, items=items, pages=pages, http_statuses=statuses,
                restarted=restarted, **extra,
            )  # fmt: skip

        while True:
            if pages >= self._max_pages:
                return done("partial", error="page_cap_reached")
            params = {"count": str(PAGE_SIZE)}
            if cursor is not None:
                params["cursor"] = cursor
            try:
                response = http.get(API_URL, params=params)
            except SafeHttpError as exc:
                return done("failed", error=exc.reason)
            pages += 1
            statuses.append(response.status_code)
            if on_page is not None:
                on_page()

            if response.status_code == 429:
                delay = parse_retry_after(response.headers.get("retry-after"), now)
                if delay is None:
                    delay = backoff_delay(consecutive_deferrals, self._rng)
                return done("deferred", retry_after_s=delay, error="http_429")
            if response.status_code == 400 and cursor is not None and not restarted:
                restarted = True  # expired or modified cursor: restart traversal once
                cursor = None
                seen_cursors.clear()
                items = []
                continue
            if response.status_code != 200:
                return done("failed", error=f"http_{response.status_code}")

            envelope = self._envelope(response.content)
            if envelope is None:
                return done("failed", error="schema_drift")
            jobs, next_cursor = envelope
            items.extend(jobs)
            if next_cursor is None or not jobs:
                return done("complete")
            if next_cursor in seen_cursors:
                return done("failed", error="cursor_repeated")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    @staticmethod
    def _envelope(content: bytes) -> tuple[list[Any], str | None] | None:
        try:
            body = json.loads(content)
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(body, dict) or not isinstance(body.get("jobs"), list):
            return None
        next_cursor = body.get("nextCursor")
        if next_cursor is not None and (
            not isinstance(next_cursor, str)
            or len(next_cursor) > MAX_CURSOR_CHARS
            or not _CURSOR_RE.match(next_cursor)
        ):
            return None
        return body["jobs"], next_cursor or None

    # --- status -------------------------------------------------------------------------

    def check_status(
        self,
        http: HttpGetter,
        ids: Sequence[str],
        *,
        now: datetime,
        last_status_at: datetime | None,
    ) -> StatusResult:
        """Batch status check ("hourly or less often", at most 100 ids per call).

        `now` is the injected clock. `last_status_at` is the start time of the previous status
        call of any outcome for this source; T17 persists it. Within `MIN_STATUS_INTERVAL_S`
        the call returns `rate_limited` without any request. Every id that is not explicitly
        `active` or `closed` stays `unknown`; nothing is closed by absence or by an error.
        """
        if not ids or len(ids) > STATUS_BATCH_MAX or not all(_ID_RE.match(i) for i in ids):
            raise ValueError("ids must be 1-100 Jobicy numeric ids")
        unknown = dict.fromkeys(ids, "unknown")
        if last_status_at is not None:
            since = (now - last_status_at).total_seconds()
            if since < MIN_STATUS_INTERVAL_S:
                return StatusResult(
                    unknown, rate_limited=True, retry_after_s=MIN_STATUS_INTERVAL_S - since
                )
        try:
            response = http.get(STATUS_URL, params={"ids": ",".join(ids)})
        except SafeHttpError as exc:
            return StatusResult(unknown, error=exc.reason)
        if response.status_code == 429:
            delay = parse_retry_after(response.headers.get("retry-after"), now)
            return StatusResult(unknown, deferred=True, retry_after_s=delay, error="http_429")
        if response.status_code != 200:
            return StatusResult(unknown, error=f"http_{response.status_code}")
        try:
            body = json.loads(response.content)
        except (ValueError, UnicodeDecodeError):
            return StatusResult(unknown, error="schema_drift")
        rows = body.get("jobs") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return StatusResult(unknown, error="schema_drift")
        statuses = dict(unknown)
        for row in rows:
            if not isinstance(row, dict):
                continue
            job_id, status = str(row.get("id")), row.get("status")
            if job_id in statuses and status in ("active", "closed"):
                statuses[job_id] = status  # anything else stays unknown, never closed
        return StatusResult(statuses)

    # --- health -------------------------------------------------------------------------

    def health(self, last: PassResult | None) -> SourceHealth:
        if last is None:
            return SourceHealth("unknown", "no pass recorded")
        if last.outcome in ("complete", "rate_limited"):
            return SourceHealth("ok")
        return SourceHealth("degraded", last.error or last.outcome)

    # --- normalize ----------------------------------------------------------------------

    def normalize(self, item: Mapping[str, Any], *, fetched_at: datetime) -> NormalizedJob:
        if not isinstance(item, Mapping):
            raise QuarantineError("schema_drift", "item is not an object")
        if "id" not in item:
            raise QuarantineError("missing_required_field", "id")
        source_job_id = _job_id(item.get("id"))
        canonical_url = _canonical_url(item.get("url"))
        title = _required_text(item, "jobTitle", MAX_TITLE)
        company = _required_text(item, "companyName", MAX_COMPANY)
        excerpt = _optional_text(item, "jobExcerpt", MAX_EXCERPT)

        description = item.get("jobDescription")
        if description is not None and not isinstance(description, str):
            raise QuarantineError("schema_drift", "jobDescription")
        if description:
            sanitized = sanitize_html(description)
            blocks, text, raw_sha = sanitized.blocks, sanitized.text, sanitized.raw_sha256
        else:
            blocks, text, raw_sha = [], "", None

        geo = classify_geo(item.get("jobGeo"))
        types = _string_list(item.get("jobType"))
        level = (
            _optional_text(item, "jobLevel", 100) if isinstance(item.get("jobLevel"), str) else None
        )
        seniority = None if level is None or level.lower() in ("any", "n/a", "") else level
        salary_min, salary_max, currency, period = _salary(item)
        categories = _string_list(item.get("jobIndustry"))
        posted_at = _posted_at(item.get("pubDate"))
        # companyLogo is deliberately ignored (D10).

        content = {
            "title": title, "company": company, "excerpt": excerpt, "text": text,
            "geo": geo.evidence.span, "arrangement": geo.work_arrangement,
            "types": types, "level": seniority, "categories": categories,
            "salary": [str(salary_min), str(salary_max), currency, period],
            "posted_at": posted_at.isoformat() if posted_at else None, "url": canonical_url,
        }  # fmt: skip
        try:
            return NormalizedJob(
                source=SOURCE_KEY,
                source_job_id=source_job_id,
                canonical_url=canonical_url,
                apply_url=None,  # D2: the free API url is the Jobicy listing
                title=title,
                company=company,
                work_arrangement=geo.work_arrangement,
                arrangement_evidence=geo.evidence,
                locations=geo.locations,
                country_restrictions=geo.countries,
                employment_type=types[0].lower() if types else None,
                seniority=seniority,
                categories=categories,
                description_sanitized=blocks,
                description_text=text,
                excerpt=excerpt,
                raw_description_sha256=raw_sha,
                salary_min=salary_min,
                salary_max=salary_max,
                salary_currency=currency,
                salary_period=period,
                sponsorship_status="unstated",  # D3: Jobicy has no sponsorship field
                posted_at=posted_at,
                fetched_at=fetched_at,
                status="active",
                adapter_version=ADAPTER_VERSION,
                license_note=LICENSE_NOTE,
                attribution_text=ATTRIBUTION_TEXT,
                raw_payload_hash=_sha256(_canonical_json(dict(item))),
                raw_hash=_sha256(_canonical_json(content)),
                dedup_key=dedup_key(company, title, geo.work_arrangement, geo.countries or []),
            )
        except ValueError as exc:  # pydantic ValidationError is a ValueError
            raise QuarantineError("validation_failed", type(exc).__name__) from exc
