"""Database-backed rate limits (work across serverless instances). Uses a `rate_events(key, at)` table that
every service database that needs limits has."""

from datetime import timedelta

from sqlalchemy import text

from .db import Database


class RateLimiter:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _count(session, key: str, window: timedelta) -> int:
        return (
            session.execute(
                text("select count(*) from rate_events where key = :k and at > now() - make_interval(secs => :s)"),
                {"k": key, "s": window.total_seconds()},
            ).scalar()
            or 0
        )

    def count(self, key: str, window: timedelta, session=None) -> int:
        if session is not None:
            return self._count(session, key, window)
        with self.db.scope() as s:
            return self._count(s, key, window)

    def record(self, key: str, session=None) -> None:
        stmt = text("insert into rate_events (key, at) values (:k, now())")
        if session is not None:
            session.execute(stmt, {"k": key})
            return
        with self.db.scope() as s:
            s.execute(stmt, {"k": key})

    def hit(self, key: str, limit: int, window: timedelta) -> bool:
        """Record an attempt in its own transaction (so it survives a rolled-back request).
        Returns False, and records nothing, when the limit is already reached."""
        with self.db.scope() as s:
            s.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": key})
            if self._count(s, key, window) >= limit:
                return False
            s.execute(text("insert into rate_events (key, at) values (:k, now())"), {"k": key})
            return True
