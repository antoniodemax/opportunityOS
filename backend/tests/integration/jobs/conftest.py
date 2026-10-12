"""Jobs API fixtures: the identity app on a migrated scratch DB, plus the ingestion socket guard."""

from __future__ import annotations

from tests.integration.identity.conftest import ienv
from tests.integration.ingest.conftest import _no_network

__all__ = ["_no_network", "ienv"]
