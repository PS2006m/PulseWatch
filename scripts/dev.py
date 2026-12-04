"""Developer CLI. Works the same on Windows, macOS and Linux.

    python scripts/dev.py init      create the databases and write local .env.* files (random secrets)
    python scripts/dev.py migrate   run the migrations and create the per-service database roles
    python scripts/dev.py run identity|monitors|checker|notifier
    python scripts/dev.py tick      trigger one scheduler tick (what the scheduler calls every minute)
    python scripts/dev.py test

The generated .env.* files are git-ignored. Local mode prints sign-in links and alert mails to the console of the
notifier and skips the reputation lookups (REPUTATION_DEV_STUB), which is only accepted when SITE_URL is localhost.
"""

import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"identity": 6811, "monitors": 6812, "checker": 6813, "notifier": 6814}
SITE = "http://localhost:6173"
DBS = {"identity": "pulsewatch_identity", "monitoring": "pulsewatch_monitoring"}


def load_env(path: Path) -> dict[str, str]:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k] = v
    return env


def url_for(admin_url: str, user: str | None, password: str | None, db: str) -> str:
    from urllib.parse import urlsplit, urlunsplit

    u = urlsplit(admin_url)
    auth = f"{user}:{password}@" if user else (f"{u.username}:{u.password}@" if u.password else f"{u.username}@")
    return urlunsplit((u.scheme, f"{auth}{u.hostname}:{u.port or 5432}", f"/{db}", "", ""))


def init(admin_url: str, force: bool) -> None:
    targets = [ROOT / n for n in (".env.db", ".env.identity", ".env.monitors", ".env.checker", ".env.notifier")]
    if not force and any(t.exists() for t in targets):
        raise SystemExit("env files already exist (use --force to overwrite)")
    with psycopg.connect(admin_url, autocommit=True) as c:
        for db in DBS.values():
            if not c.execute("select 1 from pg_database where datname = %s", (db,)).fetchone():
                c.execute(sql.SQL("create database {}").format(sql.Identifier(db)))
    pw = {r: secrets.token_urlsafe(24) for r in ("identity_svc", "monitors_svc", "checker_svc", "notifier_svc")}
    keys = {k: secrets.token_urlsafe(32) for k in ("IDENTITY_NOTIFIER", "IDENTITY_MONITORS", "CHECKER_NOTIFIER")}
    common = f"SITE_URL={SITE}\nINTERNAL_BASE_URL={SITE}\nCOOKIE_SECURE=false\n"
    files = {
        ".env.db": "# owner credentials, used only by migrate\n"
        f"MIGRATION_IDENTITY_URL={url_for(admin_url, None, None, DBS['identity'])}\n"
        f"MIGRATION_MONITORING_URL={url_for(admin_url, None, None, DBS['monitoring'])}\n"
        + "".join(f"{r.upper()}_PASSWORD={p}\n" for r, p in pw.items()),
        ".env.identity": common
        + f"IDENTITY_DATABASE_URL={url_for(admin_url, 'identity_svc', pw['identity_svc'], DBS['identity'])}\n"
        f"EDGE_KEY_IDENTITY_NOTIFIER={keys['IDENTITY_NOTIFIER']}\nEDGE_KEY_IDENTITY_MONITORS={keys['IDENTITY_MONITORS']}\n",
        ".env.monitors": common
        + f"MONITORS_DATABASE_URL={url_for(admin_url, 'monitors_svc', pw['monitors_svc'], DBS['monitoring'])}\n"
        f"EDGE_KEY_IDENTITY_MONITORS={keys['IDENTITY_MONITORS']}\n",
        ".env.checker": common
        + f"CHECKER_DATABASE_URL={url_for(admin_url, 'checker_svc', pw['checker_svc'], DBS['monitoring'])}\n"
        f"CRON_SECRET={secrets.token_urlsafe(24)}\nEDGE_KEY_CHECKER_NOTIFIER={keys['CHECKER_NOTIFIER']}\nREPUTATION_DEV_STUB=true\n",
        ".env.notifier": common
        + f"NOTIFIER_DATABASE_URL={url_for(admin_url, 'notifier_svc', pw['notifier_svc'], DBS['monitoring'])}\n"
        f"EDGE_KEY_IDENTITY_NOTIFIER={keys['IDENTITY_NOTIFIER']}\nEDGE_KEY_CHECKER_NOTIFIER={keys['CHECKER_NOTIFIER']}\n"
        "RESEND_API_KEY=\nMAIL_FROM=alerts@example.com\n",
    }
    for name, text in files.items():
        (ROOT / name).write_text(text, encoding="utf-8")
    print("databases created and .env.* files written (git-ignored). Next: python scripts/dev.py migrate")


def migrate() -> None:
    env = load_env(ROOT / ".env.db")
    base = dict(os.environ)
    for kind, key in (("identity", "MIGRATION_IDENTITY_URL"), ("monitoring", "MIGRATION_MONITORING_URL")):
        e = dict(base, MIGRATION_DATABASE_URL=env[key], **{k: v for k, v in env.items() if k.endswith("_PASSWORD")})
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", f"db/{kind}/alembic.ini", "upgrade", "head"], check=True, cwd=ROOT, env=e
        )
        subprocess.run([sys.executable, "db/provision.py", kind], check=True, cwd=ROOT, env=e)


def run(service: str) -> None:
    env = dict(os.environ, **load_env(ROOT / f".env.{service}"))
    parts = [ROOT / "libs/pulsewatch_common/src", ROOT / f"services/{service}/src"]
    env["PYTHONPATH"] = os.pathsep.join(str(p) for p in parts)
    subprocess.run(
        [sys.executable, "-m", "uvicorn", f"{service}_service.main:app", "--port", str(PORTS[service]), "--reload"],
        check=True,
        cwd=ROOT,
        env=env,
    )


def tick() -> None:
    import httpx

    secret = load_env(ROOT / ".env.checker")["CRON_SECRET"]
    r = httpx.get(f"http://127.0.0.1:{PORTS['checker']}/api/cron/tick", headers={"Authorization": f"Bearer {secret}"}, timeout=90)
    print(r.status_code, r.text)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("--admin-url", default=os.environ.get("PG_ADMIN_URL", "postgresql://postgres@localhost:5432"))
    i.add_argument("--force", action="store_true")
    sub.add_parser("migrate")
    r = sub.add_parser("run")
    r.add_argument("service", choices=PORTS)
    sub.add_parser("tick")
    sub.add_parser("test")
    a = ap.parse_args()
    if a.cmd == "init":
        init(a.admin_url, a.force)
    elif a.cmd == "migrate":
        migrate()
    elif a.cmd == "run":
        run(a.service)
    elif a.cmd == "tick":
        tick()
    elif a.cmd == "test":
        subprocess.run([sys.executable, "-m", "pytest", "-q"], check=True, cwd=ROOT)


if __name__ == "__main__":
    main()
