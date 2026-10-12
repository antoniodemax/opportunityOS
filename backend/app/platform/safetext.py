"""Free-text input types (review M2; API_SPEC 1.4, NFR-SEC-3).

``SafeText`` (single line) refuses NUL, every C0 control (including tab and newline), DEL, C1
controls and the bidi embedding/override/isolate characters (U+202A-202E, U+2066-2069).
``SafeMultiline`` additionally allows ``\\n``, ``\\r`` and ``\\t`` (notes, descriptions). A
violation is a pydantic ``ValueError``, i.e. ``422 VALIDATION_ERROR``; nothing of this kind can
reach the database (where NUL raises) and turn into a ``500``.
"""

from __future__ import annotations

import re
from typing import Annotated, Final

from pydantic import AfterValidator

_BIDI: Final = "‪-‮⁦-⁩"
_SINGLE: Final = re.compile(f"[\\x00-\\x1f\\x7f-\\x9f{_BIDI}]")
_MULTI: Final = re.compile(f"[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f{_BIDI}]")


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
