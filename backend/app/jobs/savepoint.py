"""Connection-level SAVEPOINT for per-item isolation inside one unit of work.

``Session.begin_nested()`` fires the session's ``before_commit`` hook, which
``app.platform.db.transaction`` treats as an early commit; a connection-level nested
transaction does not, and still rolls back only the work done since the savepoint.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session


@contextmanager
def savepoint(session: Session) -> Iterator[None]:
    nested = session.connection().begin_nested()
    try:
        yield
    except BaseException:
        nested.rollback()
        raise
    nested.commit()
