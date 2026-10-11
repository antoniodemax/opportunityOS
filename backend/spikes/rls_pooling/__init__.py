"""P1-T06 Spike M1.1 (local part): RLS context via set_config, DB roles, pooling.

THROWAWAY (IMPLEMENTATION_PLAN P1-T06): the schema here is a minimal stand-in for the Phase 1
identity/audit tables so the mechanisms can be proven against the Compose Postgres. Real tables
and definers arrive with P1-T07/T09/T10 migrations; what must survive is moved to ``tests/``.
Run: ``cd backend && REQUIRE_DB_TESTS=1 TEST_ADMIN_URL=... uv run --env-file ../.env pytest
spikes/rls_pooling -q -s``.
"""
