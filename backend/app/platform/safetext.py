"""Free-text input types (review M2; API_SPEC 1.4, NFR-SEC-3).

``SafeText`` (single line) refuses NUL, every C0 control (including tab and newline), DEL, C1
controls, the bidi embedding/override/isolate characters (U+202A-202E, U+2066-2069) and the
invisible marks (RG5 L4): U+200B-200F (zero-width space/non-joiner/joiner, LRM, RLM), U+061C
(Arabic letter mark), U+2060 (word joiner) and U+FEFF (zero-width no-break space). Note: this
also refuses emoji ZWJ sequences (U+200D) in free text, an accepted trade-off.
``SafeMultiline`` additionally allows ``\\n``, ``\\r`` and ``\\t`` (notes, descriptions). A
violation is a pydantic ``ValueError``, i.e. ``422 VALIDATION_ERROR``; nothing of this kind can
reach the database (where NUL raises) and turn into a ``500``.
"""

from __future__ import annotations

import re
from typing import Annotated, Final

from pydantic import AfterValidator

_BIDI: Final = "\u202a-\u202e\u2066-\u2069"
_INVISIBLE: Final = "\u200b-\u200f\u061c\u2060\ufeff"
# Character-class body of every refused character (single line); also used by the email
# pattern (app.identity.schemas) so both refuse the same set.
REFUSED_CLASS: Final = f"\\x00-\\x1f\\x7f-\\x9f{_BIDI}{_INVISIBLE}"
_SINGLE: Final = re.compile(f"[{REFUSED_CLASS}]")
_MULTI: Final = re.compile(f"[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f{_BIDI}{_INVISIBLE}]")


def check_single(value: str) -> str:
    if _SINGLE.search(value):
        raise ValueError("control or bidi characters are not allowed")
    return value


def check_multiline(value: str) -> str:
    if _MULTI.search(value):
        raise ValueError("control or bidi characters are not allowed")
    return value


SafeText = Annotated[str, AfterValidator(check_single)]
SafeMultiline = Annotated[str, AfterValidator(check_multiline)]
