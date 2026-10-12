"""Work-arrangement classification from a source's location text (FR-MATCH-4, PRD A-6).

Rules, in order, over the stripped location text:

1. Empty text: ``remote_region_unstated`` when the source flags the job remote, else ``unknown``.
2. Contains "hybrid": ``hybrid``. Contains "on-site"/"onsite"/"in office": ``onsite``.
3. After removing the word "remote" and punctuation, nothing left: ``remote_region_unstated``
   (a remote posting without a region is never worldwide).
4. Only an explicit worldwide phrase ("anywhere", "worldwide", ...): ``worldwide_remote``.
5. Every comma/slash/"or"/"and"-separated part is a known country: ``country_remote`` with the
   ISO codes in order of appearance when remote, ``onsite`` when the source says not remote,
   else ``unknown``.
6. Anything else (regions such as "Europe", unknown places, partial parses): ``unknown``.

The evidence cites the field name and the exact span of the text that was classified.
"""

from __future__ import annotations

import re

from app.matching.types import ArrangementClassification, Evidence, WorkArrangement

WORLDWIDE_PHRASES = frozenset(
    {
        "anywhere",
        "worldwide",
        "anywhere in the world",
        "work from anywhere",
        "global",
        "globally",
    }
)

COUNTRY_CODES: dict[str, str] = {
    "usa": "US",
    "us": "US",
    "u.s.": "US",
    "united states": "US",
    "united states of america": "US",
    "canada": "CA",
    "uk": "GB",
    "united kingdom": "GB",
    "great britain": "GB",
    "germany": "DE",
    "france": "FR",
    "spain": "ES",
    "portugal": "PT",
    "italy": "IT",
    "netherlands": "NL",
    "ireland": "IE",
    "poland": "PL",
    "sweden": "SE",
    "switzerland": "CH",
    "kenya": "KE",
    "nigeria": "NG",
    "south africa": "ZA",
    "uganda": "UG",
    "tanzania": "TZ",
    "rwanda": "RW",
    "ghana": "GH",
    "egypt": "EG",
    "india": "IN",
    "singapore": "SG",
    "philippines": "PH",
    "japan": "JP",
    "australia": "AU",
    "new zealand": "NZ",
    "brazil": "BR",
    "mexico": "MX",
    "argentina": "AR",
}

_HYBRID = re.compile(r"\bhybrid\b")
_ONSITE = re.compile(r"\bon[- ]?site\b|\bin[- ]office\b")
_REMOTE = re.compile(r"\bremote\b")
_PUNCT = re.compile("[()\\[\\]\\-\u2013\u2014:]")  # brackets, hyphen, en/em dash, colon
_SEPARATORS = re.compile(r",|/|;|\||&|\bor\b|\band\b")


def classify_work_arrangement(
    raw: str | None, *, remote: bool | None, field: str = "location"
) -> ArrangementClassification:
    text = raw or ""
    stripped = text.strip()
    if not stripped:
        if remote is True:
            return ArrangementClassification(
                WorkArrangement.REMOTE_REGION_UNSTATED,
                (),
                Evidence(source="remote_flag", quote="true"),
            )
        return ArrangementClassification(WorkArrangement.UNKNOWN, (), None)

    start = text.index(stripped)
    ev = Evidence(source=field, quote=stripped, span=(start, start + len(stripped)))
    low = stripped.casefold()
    if _HYBRID.search(low):
        return ArrangementClassification(WorkArrangement.HYBRID, (), ev)
    if _ONSITE.search(low):
        return ArrangementClassification(WorkArrangement.ONSITE, (), ev)

    is_remote = remote is True or bool(_REMOTE.search(low))
    rest = " ".join(_PUNCT.sub(" ", _REMOTE.sub(" ", low)).split())
    if not rest:
        arrangement = (
            WorkArrangement.REMOTE_REGION_UNSTATED if is_remote else WorkArrangement.UNKNOWN
        )
        return ArrangementClassification(arrangement, (), ev)
    if rest in WORLDWIDE_PHRASES:
        return ArrangementClassification(WorkArrangement.WORLDWIDE_REMOTE, (), ev)

    codes: list[str] = []
    for part in (p.strip() for p in _SEPARATORS.split(rest)):
        if not part:
            continue
        code = COUNTRY_CODES.get(part)
        if code is None:
            return ArrangementClassification(WorkArrangement.UNKNOWN, (), ev)
        if code not in codes:
            codes.append(code)
    if not codes:
        return ArrangementClassification(WorkArrangement.UNKNOWN, (), ev)
    if is_remote:
        return ArrangementClassification(WorkArrangement.COUNTRY_REMOTE, tuple(codes), ev)
    if remote is False:
        return ArrangementClassification(WorkArrangement.ONSITE, (), ev)
    return ArrangementClassification(WorkArrangement.UNKNOWN, (), ev)
