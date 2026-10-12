"""Jobs API service (P1-T19, P1-T20 wiring): list/search, detail, state, report, match.

Response shapes follow API_SPEC 6 and, where the spec is silent, the SPA decoders in
``src/api/jobs.ts`` (recorded in docs/PROGRESS.md "T17/T19/T20-wiring"):
- ``locations`` is a list of display strings; ``arrangement_evidence`` is
  ``{source, quote, url}``; ``salary`` is ``{min, max, currency, period}`` with decimal strings;
- ``fit.score`` and component values are decimal strings;
- detail description is ``description_sanitized`` (the T16 node tree), never raw HTML;
- every item carries non-null ``source.attribution_text`` and ``canonical_url``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy.orm import Session

from app.jobs import cursor as cursor_codec
from app.jobs import repo
from app.jobs.matching_service import Match, MatchContext
from app.jobs.repo import JobFilters
from app.matching import ALGO_VERSION
from app.platform.tenancy import TenantScope

FIT_CANDIDATES: Final = 500
SORT_NOTE: Final = "fit ranking limited to top 500 matches of filters"


def _dec(value: Any) -> str | None:
    return None if value is None else str(value)


def _salary(row: dict[str, Any]) -> dict[str, Any] | None:
    if row["salary_min"] is None and row["salary_max"] is None:
        return None
    return {
        "min": _dec(row["salary_min"]),
        "max": _dec(row["salary_max"]),
        "currency": row["salary_currency"],
        "period": row["salary_period"],
    }


def _freshness(row: dict[str, Any]) -> str:
    if row["may_be_closed"]:
        return "may_be_closed"
    if row["seen_late"] or row["source_late"] is not False:
        return "stale"
    return "fresh"


def _source(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": row["source_key"],
        "name": row["source_name"],
        "attribution_text": row["source_attribution"],
        "last_success_at": row["source_last_success_at"],
        "stale": row["source_late"] is not False,
    }


def _locations(row: dict[str, Any]) -> list[str]:
    return [str(loc["raw"]) for loc in row["locations"] or () if isinstance(loc, dict)][:50]


def _base_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "company": row["company"],
        "locations": _locations(row),
        "work_arrangement": row["work_arrangement"],
        "country_restrictions": [c.strip() for c in row["country_restrictions"] or ()],
        "posted_at": row["posted_at"],
        "fetched_at": row["fetched_at"],
        "freshness": _freshness(row),
        "source": _source(row),
        "canonical_url": row["canonical_url"],
        "apply_url": row["apply_url"],
        "salary": _salary(row),
        "sponsorship_status": row["sponsorship_status"],
        "state": {
            "saved": row["saved_at"] is not None,
            "dismissed": row["dismissed_at"] is not None,
        },
    }


def _list_item(row: dict[str, Any], m: Match | Exception | None) -> dict[str, Any]:
    item = _base_item(row)
    if isinstance(m, Match):
        item["fit"] = m.summary()
        item["eligibility_summary"] = m.overall
    else:
        item["fit"] = None
        item["fit_error"] = "unavailable"
        item["eligibility_summary"] = "unknown"
    return item


def _filters_key(f: JobFilters) -> dict[str, Any]:
    return {k: getattr(f, k) for k in JobFilters.__slots__}


def list_jobs(
    session: Session,
    scope: TenantScope,
    f: JobFilters,
    *,
    sort: str,
    limit: int,
    cursor: str | None,
    cursor_key: bytes,
) -> dict[str, Any]:
    # Review L5: the cursor MAC also binds the caller, so a cursor is useless to anyone else.
    digest = cursor_codec.filters_digest({**_filters_key(f), "user": str(scope.user_id)})
    position = None if cursor is None else cursor_codec.decode(cursor_key, cursor, sort, digest)
    ctx = MatchContext(session, scope)
    body: dict[str, Any] = {}
    if sort == "posted_desc":
        after = None
        if position is not None:
            try:
                after = (datetime.fromisoformat(str(position[0])), uuid.UUID(str(position[1])))
            except (ValueError, IndexError) as exc:
                from app.platform.errors import BadRequest

                raise BadRequest() from exc
        rows = repo.search_posted(session, scope, f, limit=limit + 1, after=after)
        page, more = rows[:limit], len(rows) > limit
        next_position = [page[-1]["sort_key"].isoformat(), str(page[-1]["id"])] if more else None
        matches = ctx.matches(page)
    else:  # fit_desc: rank only the first FIT_CANDIDATES filtered rows (ARCHITECTURE 12)
        candidates = repo.search_posted(session, scope, f, limit=FIT_CANDIDATES, after=None)
        matches = ctx.matches(candidates, store=False)  # review M3: no write per candidate

        def rank(row: dict[str, Any]) -> tuple[bool, Decimal, str]:
            m = matches[row["id"]]
            score = m.fit_score if isinstance(m, Match) else None
            # scored first, higher fit first, ties by id descending
            return (score is None, -(score or Decimal(0)), _neg(row["id"]))

        ordered = sorted(candidates, key=rank)
        start = 0
        if position is not None:
            ids = [str(r["id"]) for r in ordered]
            try:
                start = ids.index(str(position[0])) + 1
            except (ValueError, IndexError):
                start = len(ids)  # the anchor left the candidate set: end of the ranking
        page = ordered[start : start + limit]
        more = start + limit < len(ordered)
        next_position = [str(page[-1]["id"])] if more and page else None
        body["sort_note"] = SORT_NOTE
    items = [_list_item(r, matches.get(r["id"])) for r in page]
    body.update(
        {
            "items": items,
            "next_cursor": None
            if next_position is None
            else cursor_codec.encode(cursor_key, sort, digest, next_position),
            "approx_total": repo.count_filtered(session, scope, f),
            "partial": any("fit_error" in i for i in items),
        }
    )
    return body


def _neg(value: uuid.UUID) -> str:
    """Descending-id tiebreak inside an ascending sort: invert every hex digit."""
    return value.hex.translate(str.maketrans("0123456789abcdef", "fedcba9876543210"))


def _evidence(row: dict[str, Any]) -> dict[str, Any] | None:
    ev = row["arrangement_evidence"]
    if not isinstance(ev, dict):
        return None
    return {"source": ev.get("field") or "unknown", "quote": ev.get("span"), "url": None}


def match_body(m: Match) -> dict[str, Any]:
    return {
        "algo_version": ALGO_VERSION,
        "profile_revision": m.profile_revision,
        "fit": m.detail(),
        "eligibility": m.eligibility,
        "high_fit_ineligible": m.high_fit_ineligible(),
        "computed_at": m.computed_at,
    }


def get_job(session: Session, scope: TenantScope, job_id: uuid.UUID) -> dict[str, Any]:
    row = repo.get_visible_job(session, scope, job_id)
    body = _base_item(row)
    body["arrangement_evidence"] = _evidence(row)
    body["description_sanitized"] = row["description_sanitized"] or []
    body["sources"] = [body["source"]]
    body["sponsorship"] = {
        "status": row["sponsorship_status"],
        "evidence_quote": row["sponsorship_evidence_quote"],
        "evidence_url": row["sponsorship_evidence_url"],
    }
    ctx = MatchContext(session, scope)
    result = ctx.matches([row])[row["id"]]
    if isinstance(result, Match):
        body.update(
            {
                "algo_version": ALGO_VERSION,
                "profile_revision": result.profile_revision,
                "fit": result.detail(),
                "eligibility": result.eligibility,
                "eligibility_summary": result.overall,
                "high_fit_ineligible": result.high_fit_ineligible(),
            }
        )
    else:
        body.update(
            {"fit": None, "fit_error": "unavailable", "eligibility": None,
             "eligibility_summary": "unknown"}
        )  # fmt: skip
    return body


def get_match(session: Session, scope: TenantScope, job_id: uuid.UUID) -> dict[str, Any]:
    row = repo.get_visible_job(session, scope, job_id)
    return match_body(MatchContext(session, scope).one(row))


def set_state(
    session: Session, scope: TenantScope, job_id: uuid.UUID, *, saved: bool, dismissed: bool
) -> None:
    repo.require_visible(session, scope, job_id)
    repo.set_state(session, scope, job_id, saved=saved, dismissed=dismissed)


def report_job(
    session: Session, scope: TenantScope, job_id: uuid.UUID, reason: str, note: str | None
) -> dict[str, Any]:
    repo.require_visible(session, scope, job_id)
    row = repo.create_report(session, scope, job_id, reason, (note or "").strip() or None)
    return {
        "id": str(row["id"]),
        "job_id": str(row["job_id"]),
        "reason": row["reason"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


def utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def export_user_data(session: Session, scope: TenantScope) -> dict[str, Any]:
    """Jobs part of the user's export (P1-T21): saved/dismissed states and own reports. The
    match cache is derived data and is excluded (FR-PRIV-1)."""
    return {
        "job_states": [
            {
                "job_id": str(r["job_id"]),
                "saved": r["saved_at"] is not None,
                "saved_at": _iso(r["saved_at"]),
                "dismissed": r["dismissed_at"] is not None,
                "dismissed_at": _iso(r["dismissed_at"]),
                "updated_at": _iso(r["updated_at"]),
            }
            for r in repo.export_states(session, scope)
        ],
        "job_reports": [
            {
                "id": str(r["id"]),
                "job_id": str(r["job_id"]),
                "reason": r["reason"],
                "note": r["note"],
                "status": r["status"],
                "created_at": _iso(r["created_at"]),
                "resolved_at": _iso(r["resolved_at"]),
            }
            for r in repo.export_reports(session, scope)
        ],
    }
