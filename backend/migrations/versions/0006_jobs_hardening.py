"""Jobs hardening after the T17/T19/T20 review (L4, L8).

Revision ID: 0006_jobs_hardening
Revises: 0005_sources_jobs
Create Date: 2026-10-12

- L4: ``jobs_url_host_check`` fires only on INSERT and on ``UPDATE OF canonical_url, apply_url,
  source_id`` (DATABASE_SCHEMA 5.3 N-4), so lifecycle updates (``last_seen_at``,
  ``missed_refreshes``) no longer pay a ``sources`` lookup. Written as SQL because the
  ``create_trigger`` helper does not express ``UPDATE OF``; still ``ENABLE ALWAYS``.
- L8: ``jobs.sponsorship_evidence_url`` becomes ``public.safe_https_url`` (same domain as the
  other stored URLs). The table holds no row with a non-NULL value (Jobicy is always
  ``unstated``), so the conversion validates nothing and rewrites nothing of substance.
Downgrade restores the 0005 trigger and column type.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006_jobs_hardening"
down_revision: str | None = "0005_sources_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _trigger(timing: str) -> None:
    op.execute("DROP TRIGGER jobs_url_host_check ON public.jobs")
    op.execute(
        f"CREATE TRIGGER jobs_url_host_check {timing} ON public.jobs "
        "FOR EACH ROW EXECUTE FUNCTION public.jobs_url_host_check()"
    )
    op.execute("ALTER TABLE public.jobs ENABLE ALWAYS TRIGGER jobs_url_host_check")


def upgrade() -> None:
    _trigger("BEFORE INSERT OR UPDATE OF canonical_url, apply_url, source_id")
    # migration-lint: allow type-change -- text to a text domain; column is NULL on every row
    op.execute(
        "ALTER TABLE public.jobs ALTER COLUMN sponsorship_evidence_url TYPE public.safe_https_url"
    )


def downgrade() -> None:
    # migration-lint: allow type-change -- downgrade restores the 0005 type
    op.execute("ALTER TABLE public.jobs ALTER COLUMN sponsorship_evidence_url TYPE text")
    _trigger("BEFORE INSERT OR UPDATE")
