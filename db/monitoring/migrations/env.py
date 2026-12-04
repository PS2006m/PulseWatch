"""Migrations run with the OWNER credentials (MIGRATION_DATABASE_URL), never with a service role."""

import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

ROOT = Path(__file__).resolve().parents[3]
for p in (ROOT / "libs" / "pulsewatch_common" / "src", ROOT / "services" / "monitors" / "src"):
    sys.path.insert(0, str(p))

from pulsewatch_common.monitoring_models import Base  # noqa: E402

target_metadata = Base.metadata


def _url() -> str:
    u = os.environ["MIGRATION_DATABASE_URL"]
    if u.startswith("postgres://"):
        u = "postgresql://" + u[len("postgres://") :]
    return u.replace("postgresql://", "postgresql+psycopg://", 1) if u.startswith("postgresql://") else u


with create_engine(_url(), poolclass=pool.NullPool).connect() as connection:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()
