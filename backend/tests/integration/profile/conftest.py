"""Profile integration fixtures: reuse the identity app fixture (real app, migrated scratch DB)."""

from __future__ import annotations

from tests.integration.identity.conftest import ienv

__all__ = ["ienv"]
