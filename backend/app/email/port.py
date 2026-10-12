"""Email port (P1-T09 acceptance 4). Adapters: ``outbox`` (DEV-ONLY) and ``smtp``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    body: str
    link: str | None = None  # the one-time link (fragment-carried token); never logged

    def __repr__(self) -> str:
        return f"EmailMessage(subject={self.subject!r}, <redacted>)"


class EmailSender(Protocol):
    def send(self, message: EmailMessage) -> None: ...
