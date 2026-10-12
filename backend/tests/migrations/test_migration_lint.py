"""Migration lint (P1-T03 acceptance 5): real versions are clean; the linter is sensitive."""

from __future__ import annotations

import textwrap

import pytest
from app.platform.migrate import BACKEND_DIR

from tests.migrations.migration_lint import lint_directory, lint_source


def test_shipped_migrations_pass_the_lint() -> None:
    assert lint_directory(BACKEND_DIR / "migrations" / "versions") == []


@pytest.mark.parametrize(
    ("body", "rule"),
    [
        ('op.drop_column("users", "nickname")', "drop"),
        ('op.drop_table("jobs")', "drop"),
        ('op.alter_column("jobs", "title", type_=sa.Text())', "type-change"),
        ('op.create_index("ix_jobs_title", "jobs", ["title"])', "index-not-concurrent"),
        ('op.execute("DROP TABLE public.jobs")', "drop"),
        ('op.execute("ALTER TABLE jobs DROP COLUMN title")', "drop"),
        ('op.execute("ALTER TABLE jobs ALTER COLUMN title TYPE text")', "type-change"),
        ('op.execute("create unique index ix_a on jobs (a)")', "index-not-concurrent"),
    ],
)
def test_flags_destructive_or_locking_steps(body: str, rule: str) -> None:
    source = f"def upgrade():\n    {body}\n"
    assert [f.rule for f in lint_source(source)] == [rule]


def test_annotation_with_plan_allows_and_without_plan_does_not() -> None:
    allowed = textwrap.dedent(
        """
        def upgrade():
            # migration-lint: allow drop -- expand/contract plan PLAN-0007 step 3 (N+2)
            op.drop_column("users", "nickname")
        """
    )
    assert lint_source(allowed) == []
    no_plan = allowed.replace(" -- expand/contract plan PLAN-0007 step 3 (N+2)", "")
    assert [f.rule for f in lint_source(no_plan)] == ["drop"]
    wrong_rule = allowed.replace("allow drop", "allow type-change")
    assert [f.rule for f in lint_source(wrong_rule)] == ["drop"]


def test_concurrent_index_and_downgrade_drops_are_fine() -> None:
    source = textwrap.dedent(
        """
        def upgrade():
            op.create_index("ix_a", "t", ["a"], postgresql_concurrently=True)
            op.execute("CREATE INDEX CONCURRENTLY ix_b ON t (b)")

        def downgrade():
            op.drop_table("t")
            op.execute("DROP TABLE t")
        """
    )
    assert lint_source(source) == []


def test_module_level_helpers_called_by_upgrade_are_linted() -> None:
    """P1-T07: a step moved into a helper function must not escape the lint."""
    source = textwrap.dedent(
        """
        def _create_tables():
            op.execute("CREATE INDEX ix_a ON t (a)")
            op.drop_table("old")

        def _drop_everything():  # used by downgrade only, still linted: annotate or inline
            pass

        def upgrade():
            _create_tables()

        def downgrade():
            op.execute("DROP TABLE t")
        """
    )
    assert sorted(f.rule for f in lint_source(source)) == ["drop", "index-not-concurrent"]
