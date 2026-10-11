"""Baseline: extension schema, pgcrypto, TRUNCATE guard function, alembic_version read grant.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-10-11

Creates no tables (table migrations arrive with their tasks, P1-T03 acceptance 1).
- Schema ``ext`` owned by app_migrator; USAGE for the owner roles only (DATABASE_SCHEMA 2.1);
  ``pgcrypto`` installed into it (trusted extension; used by definer functions as ext.hmac,
  2.5). No PUBLIC access, so app roles cannot call ext functions directly.
- ``public.block_truncate()``: the invoker trigger function behind
  ``helpers.block_truncate(table)`` (DATABASE_SCHEMA 2.1 L-1); no EXECUTE for PUBLIC.
- ``SELECT`` on ``alembic_version`` for app_api/app_worker so /readyz can compare the
  database revision with the shipped head (EP-OPS-02). Alembic creates that table before
  the first revision runs and never drops it on downgrade.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from migrations.helpers import OWNER_ROLES, harden_invoker_function

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OWNERS = ", ".join(OWNER_ROLES)


def upgrade() -> None:
    op.execute("CREATE SCHEMA ext")
    op.execute("REVOKE ALL ON SCHEMA ext FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA ext TO {_OWNERS}")
    op.execute("CREATE EXTENSION pgcrypto WITH SCHEMA ext")

    op.execute(
        """
        CREATE FUNCTION public.block_truncate() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF current_user <> 'app_migrator' THEN
            RAISE EXCEPTION 'TRUNCATE is not permitted on %', TG_TABLE_NAME
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NULL;
        END
        $$
        """
    )
    harden_invoker_function("public.block_truncate()")

    op.execute("REVOKE ALL ON TABLE public.alembic_version FROM PUBLIC")
    op.execute("GRANT SELECT ON TABLE public.alembic_version TO app_api, app_worker")


def downgrade() -> None:
    op.execute("REVOKE ALL ON TABLE public.alembic_version FROM app_api, app_worker")
    op.execute("DROP FUNCTION public.block_truncate()")
    op.execute("DROP EXTENSION pgcrypto")
    op.execute("DROP SCHEMA ext")
