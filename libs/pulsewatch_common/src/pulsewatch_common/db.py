"""Database access for one service. Serverless friendly: no connection pool (the provider's pooler does it)."""

from collections.abc import Callable
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool


class Database:
    def __init__(self, url_getter: Callable[[], str]):
        self._url_getter = url_getter
        self._engine = None
        self._factory = None

    def engine(self):
        if self._engine is None:
            self._engine = create_engine(
                self._url_getter(),
                poolclass=NullPool,
                pool_pre_ping=True,
                # prepare_threshold=None keeps it working behind a transaction-mode pooler (Neon pooled endpoint)
                connect_args={"connect_timeout": 5, "prepare_threshold": None},
            )
            self._factory = sessionmaker(self._engine, expire_on_commit=False)
        return self._engine

    def reset(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
        self._engine = self._factory = None

    def session(self, rls_user: str | None = None) -> Session:
        """A new session. With `rls_user`, the transaction is pinned to that user for Postgres row-level
        security (policies read current_setting('app.user_id')); the setting vanishes when the transaction ends."""
        self.engine()
        s = self._factory()
        if rls_user is not None:
            s.execute(text("select set_config('app.user_id', :u, true)"), {"u": rls_user})
        return s

    @contextmanager
    def scope(self, rls_user: str | None = None):
        s = self.session(rls_user)
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()
