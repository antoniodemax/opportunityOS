"""Tenant table registry (P1-T08; DATABASE_SCHEMA 2.2, 2.3; ADR 0004).

Every table in schema ``public`` is listed with its ownership class. The registry test
(tests/security/test_rls_registry.py) diffs this against the migrated catalog and fails for an
unlisted table, a ``user_id`` table that is not U/C or lacks ENABLED + FORCED RLS, or a U/C
table without the fail-closed ``app.user_id`` policy. ``USER_OWNED`` (class U/C) drives the
repository scope lint and the cross-user matrix (every U/C entry needs a matrix resource in
tests/security/matrix.py unless it records ``matrix_exempt``).

A task that adds a table adds its entry in the same PR; a table that a later task creates is
listed with ``planned`` set to that task, and the test fails once it exists until the flag is
removed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final


class Ownership(StrEnum):
    U = "U"  # user-owned (user_id)
    C = "C"  # child of a U row (denormalized user_id preferred)
    G = "G"  # global reference data
    S = "S"  # system / operational


@dataclass(frozen=True)
class TableEntry:
    name: str  # schema-qualified
    ownership: Ownership
    owner_column: str | None = None  # U/C only: column the RLS policy and scope filter use
    models: tuple[str, ...] = ()  # SQLAlchemy model class names (repository scope lint)
    planned: str | None = None  # task that creates the table; None once it exists
    matrix_exempt: str | None = None  # U/C only: why there is no cross-user matrix resource


_ENTRIES: Final[tuple[TableEntry, ...]] = (
    # 0001_baseline
    TableEntry("public.alembic_version", Ownership.S),
    # Identity (P1-T09): the class U root; RLS uses `id` in place of user_id (2.3).
    TableEntry(
        "public.users",
        Ownership.U,
        "id",
        models=("User",),
    ),
    # 0002_audit_queue (P1-T07)
    TableEntry("public.background_jobs", Ownership.S),
    TableEntry("public.audit_events", Ownership.S),
    TableEntry("public.audit_chain_heads", Ownership.S),
    TableEntry(
        "public.audit_principals",
        Ownership.U,  # U-like system table (2.2): user_id column, RLS enabled and forced
        "user_id",
        matrix_exempt="app roles hold no privilege on it; definer functions only (2.1, 6.2)",
    ),
    TableEntry("public.auth_failure_events", Ownership.S),
    # 0003_identity (P1-T09/T10)
    TableEntry(
        "public.sessions",
        Ownership.C,
        "user_id",
        models=("UserSession",),
    ),
    TableEntry(
        "public.one_time_tokens",
        Ownership.C,
        "user_id",
        models=("OneTimeToken",),
    ),
    TableEntry("public.policy_documents", Ownership.G),
    TableEntry("public.policy_acceptances", Ownership.C, "user_id", models=("PolicyAcceptance",)),
    TableEntry("public.registration_invites", Ownership.S),
    TableEntry("public.system_settings", Ownership.S),
    TableEntry("public.gate_keys", Ownership.S),
    TableEntry("public.rate_limit_buckets", Ownership.S),
    # 0004_profile (P1-T12): all class C with denormalized user_id (DATABASE_SCHEMA 4).
    TableEntry("public.profiles", Ownership.C, "user_id", models=("Profile",)),
    TableEntry("public.profile_skills", Ownership.C, "user_id", models=("ProfileSkill",)),
    TableEntry("public.profile_experiences", Ownership.C, "user_id", models=("ProfileExperience",)),
    TableEntry("public.profile_educations", Ownership.C, "user_id", models=("ProfileEducation",)),
    TableEntry("public.profile_projects", Ownership.C, "user_id", models=("ProfileProject",)),
    TableEntry("public.profile_credentials", Ownership.C, "user_id", models=("ProfileCredential",)),
    TableEntry("public.profile_links", Ownership.C, "user_id", models=("ProfileLink",)),
    # 0005_sources_jobs (P1-T17/T19/T20; DATABASE_SCHEMA 5.1-5.7).
    TableEntry("public.sources", Ownership.G),
    TableEntry("public.source_runs", Ownership.S),
    TableEntry("public.jobs", Ownership.G),
    TableEntry("public.job_tombstones", Ownership.G),
    TableEntry("public.job_user_states", Ownership.C, "user_id", models=("JobUserState",)),
    TableEntry("public.job_reports", Ownership.C, "user_id", models=("JobReport",)),
    TableEntry("public.match_results", Ownership.C, "user_id", models=("MatchResultRow",)),
    # 0007_privacy (P1-T21; DATABASE_SCHEMA 6.3): keyed by the audit principal, not user_id, so
    # the row survives the purge; no personal data; definer access only.
    TableEntry("public.deletion_requests", Ownership.S),
)

TABLES: Final = MappingProxyType({e.name: e for e in _ENTRIES})
USER_OWNED: Final = MappingProxyType(
    {e.name: e for e in _ENTRIES if e.ownership in (Ownership.U, Ownership.C)}
)
