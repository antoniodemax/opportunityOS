"""Job errors and the ``last_error`` format (DATABASE_SCHEMA 1, 6.1; SEC-LOG-06).

``last_error`` stores ``<ExceptionClass>:<STABLE_CODE>`` only, never the message text, payload
fragments, URLs or addresses. The database CHECK ``ck_background_jobs_last_error`` enforces the
same shape.
"""

from __future__ import annotations

import re

DEFAULT_CODE = "JOB_FAILED"
_CLASS = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


class JobError(Exception):
    """A handler failure with a stable machine code (retried with backoff)."""

    code: str = DEFAULT_CODE

    def __init__(self, *args: object, code: str | None = None) -> None:
        super().__init__(*args)
        if code is not None:
            self.code = code


class PermanentJobError(JobError):
    """Retrying cannot help (binding mismatch, unknown type): the job goes ``dead`` now."""


class UnknownJobType(PermanentJobError):
    code = "UNKNOWN_JOB_TYPE"


class LeaseLost(RuntimeError):
    """The job is no longer ``running`` under this worker's lease (another worker took it)."""


def format_last_error(exc: BaseException) -> str:
    name = type(exc).__name__
    if not (name.isascii() and _CLASS.fullmatch(name)):
        name = "Exception"
    code = getattr(exc, "code", DEFAULT_CODE) if isinstance(exc, JobError) else DEFAULT_CODE
    if not (isinstance(code, str) and _CODE.fullmatch(code)):
        code = DEFAULT_CODE
    return f"{name}:{code}"
