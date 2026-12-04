"""global_monitor_count(): lets the monitors role enforce the platform-wide cap without being able to read
other users' rows (row-level security would otherwise hide them from a plain count).

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        create or replace function global_monitor_count() returns bigint
        language sql security definer set search_path = public as
        $$ select count(*) from monitors $$
    """)
    op.execute("revoke all on function global_monitor_count() from public")


def downgrade() -> None:
    op.execute("drop function if exists global_monitor_count()")
