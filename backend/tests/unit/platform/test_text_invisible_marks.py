"""RG5 review L4: zero-width and bidi marks are refused in free text and in email addresses.

Refused (in addition to C0/DEL/C1 and the bidi embeddings/overrides/isolates): U+200B-U+200F
(zero-width space/non-joiner/joiner, LRM, RLM), U+061C (Arabic letter mark), U+2060 (word
joiner), U+FEFF (zero-width no-break space / BOM). Real addresses and ordinary text keep
working. Validation goes through the real pydantic models (Rust regex engine).
"""

from __future__ import annotations

import pytest
from app.identity.schemas import EmailIn
from app.platform.safetext import SafeMultiline, SafeText
from pydantic import TypeAdapter, ValidationError

MARKS = ["\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u061c", "\u2060", "\ufeff"]
SINGLE = TypeAdapter(SafeText)
MULTI = TypeAdapter(SafeMultiline)


@pytest.mark.parametrize("mark", MARKS, ids=lambda m: f"U+{ord(m):04X}")
def test_safetext_refuses_invisible_marks(mark: str) -> None:
    for adapter in (SINGLE, MULTI):
        with pytest.raises(ValidationError):
            adapter.validate_python(f"Back{mark}end")


@pytest.mark.parametrize("mark", MARKS, ids=lambda m: f"U+{ord(m):04X}")
def test_email_refuses_invisible_marks(mark: str) -> None:
    for address in (f"ad{mark}min@example.test", f"admin@exa{mark}mple.test", f"{mark}a@b.io"):
        with pytest.raises(ValidationError):
            EmailIn(email=address)


@pytest.mark.parametrize(
    "value",
    ["Senior Backend Engineer", "Café crème, naïve résumé", "東京のエンジニア", "مهندس برمجيات"],
)
def test_safetext_still_accepts_ordinary_text(value: str) -> None:
    assert SINGLE.validate_python(value) == value
    assert MULTI.validate_python(value + "\nsecond line") == value + "\nsecond line"


@pytest.mark.parametrize(
    "address",
    [
        "first.last+jobs@example.test",
        "o'connor@example.test",
        "user@bücher.example",
        "用户@例子.测试",
        "a@b.co",
    ],
)
def test_email_still_accepts_valid_addresses(address: str) -> None:
    assert EmailIn(email=address).email == address
