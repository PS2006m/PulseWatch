"""Create the least-privilege database roles and apply the grants / row-level security.

Run once per database branch after the migrations, with OWNER credentials:

    MIGRATION_DATABASE_URL=...  python db/provision.py identity
    MIGRATION_DATABASE_URL=...  python db/provision.py monitoring

Role passwords come from the environment (IDENTITY_SVC_PASSWORD, MONITORS_SVC_PASSWORD, CHECKER_SVC_PASSWORD,
NOTIFIER_SVC_PASSWORD) and are never written to disk by this script. Safe to re-run: roles are created or have
their password rotated, and the grants are idempotent."""

import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

HERE = Path(__file__).resolve().parent
ROLES = {"identity": ["identity_svc"], "monitoring": ["monitors_svc", "checker_svc", "notifier_svc"]}


def provision(kind: str, url: str, passwords: dict[str, str]) -> None:
    if url.startswith("postgresql+psycopg://"):
        url = "postgresql://" + url[len("postgresql+psycopg://") :]
    with psycopg.connect(url, autocommit=True) as conn:
        for role in ROLES[kind]:
            pw = passwords[role]
            exists = conn.execute("select 1 from pg_roles where rolname = %s", (role,)).fetchone()
            verb = "alter" if exists else "create"
            conn.execute(
                sql.SQL(verb + " role {} login password {} nosuperuser nocreatedb nocreaterole noinherit").format(
                    sql.Identifier(role), sql.Literal(pw)
                )
            )
        conn.execute((HERE / kind / "grants.sql").read_text(encoding="utf-8"))


def main() -> None:
    kind = sys.argv[1] if len(sys.argv) > 1 else ""
    if kind not in ROLES:
        raise SystemExit("usage: provision.py identity|monitoring")
    pw = {r: os.environ[r.upper() + "_PASSWORD"] for r in ROLES[kind]}
    provision(kind, os.environ["MIGRATION_DATABASE_URL"], pw)
    print(f"provisioned {kind}: {', '.join(ROLES[kind])}")


if __name__ == "__main__":
    main()
