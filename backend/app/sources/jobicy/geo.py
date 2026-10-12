"""`jobGeo` -> work arrangement heuristics (P1-T16 acceptance 2, FR-MATCH-4).

Jobicy is a remote-only feed, and `jobGeo` is free text ("Anywhere", "USA", "Canada, USA",
"Europe", "APAC"). Rules, conservative by design (missing data never means eligible):
- "Anywhere"/"Worldwide"/"Global" -> `worldwide_remote`.
- Absent/empty -> `remote_region_unstated` (remote feed, region not stated).
- A bare "Remote" -> `remote_region_unstated`, NEVER worldwide.
- Every token maps to a known country -> `country_remote` with ISO 3166-1 alpha-2 codes.
- Any region token (Europe, EMEA, APAC, LATAM, ...) -> `unknown` (the DATABASE_SCHEMA 5.3
  vocabulary has no region value; eligibility stays unknown, never eligible).
- Anything else -> `unknown`.
Every result records the source field, the verbatim span and the rule (FR-MATCH-4.2).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any

from app.sources.adapter import Evidence, Location, WorkArrangement
from app.sources.sanitize import to_plain_text

_WORLDWIDE = frozenset(
    {"anywhere", "worldwide", "global", "anywhere in the world", "remote worldwide",
     "worldwide remote", "remote anywhere", "remote - worldwide", "remote - anywhere"}
)  # fmt: skip
_BARE_REMOTE = frozenset({"remote", "fully remote", "100% remote", "remote only"})
_REGIONS = frozenset(
    {"europe", "eu", "emea", "america", "apac", "asia", "asia pacific", "latam", "latin america",
     "americas", "north america", "south america", "central america", "africa",
     "middle east", "mena", "oceania", "nordics", "scandinavia", "dach", "benelux",
     "eastern europe", "western europe", "southeast asia", "caribbean", "cet", "est", "pst"}
)  # fmt: skip
_SPLIT = re.compile(r"\s*(?:,|;|/|\||\band\b|&|\bor\b)\s*", re.IGNORECASE)

# Name/alias -> ISO 3166-1 alpha-2. Unlisted names stay `unknown` (safe default).
_COUNTRIES: dict[str, str] = {
    "usa": "US", "us": "US", "u.s.": "US", "u.s.a.": "US", "united states": "US",
    "united states of america": "US",
    "uk": "GB", "u.k.": "GB", "united kingdom": "GB", "great britain": "GB", "britain": "GB",
    "england": "GB", "scotland": "GB", "wales": "GB", "northern ireland": "GB",
    "canada": "CA", "mexico": "MX", "brazil": "BR", "argentina": "AR", "chile": "CL",
    "colombia": "CO", "peru": "PE", "uruguay": "UY", "costa rica": "CR",
    "germany": "DE", "france": "FR", "spain": "ES", "portugal": "PT", "italy": "IT",
    "netherlands": "NL", "the netherlands": "NL", "holland": "NL", "belgium": "BE",
    "luxembourg": "LU", "ireland": "IE", "switzerland": "CH", "austria": "AT",
    "sweden": "SE", "norway": "NO", "denmark": "DK", "finland": "FI", "iceland": "IS",
    "poland": "PL", "czechia": "CZ", "czech republic": "CZ", "slovakia": "SK",
    "hungary": "HU", "romania": "RO", "bulgaria": "BG", "greece": "GR", "croatia": "HR",
    "serbia": "RS", "slovenia": "SI", "estonia": "EE", "latvia": "LV", "lithuania": "LT",
    "ukraine": "UA", "turkey": "TR", "turkiye": "TR", "cyprus": "CY", "malta": "MT",
    "israel": "IL", "united arab emirates": "AE", "uae": "AE", "saudi arabia": "SA",
    "egypt": "EG", "morocco": "MA", "nigeria": "NG", "kenya": "KE", "ghana": "GH",
    "south africa": "ZA", "uganda": "UG", "tanzania": "TZ", "rwanda": "RW", "ethiopia": "ET",
    "india": "IN", "pakistan": "PK", "bangladesh": "BD", "sri lanka": "LK",
    "philippines": "PH", "indonesia": "ID", "malaysia": "MY", "singapore": "SG",
    "thailand": "TH", "vietnam": "VN", "japan": "JP", "south korea": "KR", "korea": "KR",
    "china": "CN", "hong kong": "HK", "taiwan": "TW", "australia": "AU",
    "new zealand": "NZ",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class GeoResult:
    work_arrangement: WorkArrangement
    countries: list[str] | None
    locations: list[Location]
    evidence: Evidence


def _key(token: str) -> str:
    return re.sub(r"\s+", " ", token.strip().casefold())


def classify_geo(raw: Any) -> GeoResult:
    if isinstance(raw, str):
        # Review M1: same path as every other text field (markup dropped, controls, bidi
        # overrides, NUL and contact details stripped) BEFORE it can reach `locations[].raw`
        # or `arrangement_evidence.span`.
        raw = to_plain_text(html.unescape(raw), 400)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return GeoResult(
            "remote_region_unstated", None, [], Evidence("jobGeo", "", "missing_geo_remote_feed")
        )
    if not isinstance(raw, str):
        return GeoResult("unknown", None, [], Evidence("jobGeo", "", "unparseable"))
    span = raw.strip()[:200]
    key = _key(span)
    if key in _WORLDWIDE:
        return GeoResult(
            "worldwide_remote", None, [Location(span)], Evidence("jobGeo", span, "worldwide")
        )
    if key in _BARE_REMOTE:
        return GeoResult(
            "remote_region_unstated", None, [Location(span)],
            Evidence("jobGeo", span, "remote_without_region"),
        )  # fmt: skip
    tokens = [t.strip() for t in _SPLIT.split(span) if t and t.strip()]
    locations: list[Location] = []
    codes: list[str] = []
    has_region = False
    unmapped = False
    for token in tokens:
        tkey = _key(token)
        code = _COUNTRIES.get(tkey)
        locations.append(Location(token, code))
        if code is not None:
            if code not in codes:
                codes.append(code)
        elif tkey in _REGIONS:
            has_region = True
        else:
            unmapped = True
    if has_region:
        return GeoResult("unknown", None, locations, Evidence("jobGeo", span, "region"))
    if unmapped or not codes:
        return GeoResult("unknown", None, locations, Evidence("jobGeo", span, "unparseable"))
    return GeoResult("country_remote", codes, locations, Evidence("jobGeo", span, "country_list"))
