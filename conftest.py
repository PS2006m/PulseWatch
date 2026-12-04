"""Shared test fixtures: a real PostgreSQL with the two service databases, every service wired together
in-process (no network), and a tiny gateway that routes /api paths like the production gateway does."""

import asyncio
import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
for p in (
    ROOT / "libs/pulsewatch_common/src",
    ROOT / "services/identity/src",
    ROOT / "services/monitors/src",
    ROOT / "services/checker/src",
    ROOT / "services/notifier/src",
):
    sys.path.insert(0, str(p))

PG = os.environ.get("TEST_PG_URL", "postgresql://postgres@localhost:6432")
ID_DB, MON_DB = "pw_identity_test", "pw_monitoring_test"
PASSWORDS = {"identity_svc": "t-identity", "monitors_svc": "t-monitors", "checker_svc": "t-checker", "notifier_svc": "t-notifier"}
ORIGIN = "http://localhost:6173"
BASE = "http://pulsewatch.test"  # all internal calls go through one base URL, like the production routing table
KEYS = {
    "IDENTITY_NOTIFIER": "k-identity-notifier",
    "IDENTITY_MONITORS": "k-identity-monitors",
    "CHECKER_NOTIFIER": "k-checker-notifier",
}


def role_url(role: str, db: str) -> str:
    u = urlsplit(PG)
    return urlunsplit((u.scheme, f"{role}:{PASSWORDS[role]}@{u.hostname}:{u.port}", f"/{db}", "", ""))


def owner_url(db: str) -> str:
    return f"{PG}/{db}"


@pytest.fixture(scope="session", autouse=True)
def databases():
    """Migrate both databases and create the service roles (so every test runs with real least-privilege roles)."""

    def run(args, env_extra):
        env = dict(os.environ, **env_extra)
        subprocess.run([sys.executable, *args], check=True, env=env, cwd=ROOT)

    run(["-m", "alembic", "-c", "db/identity/alembic.ini", "upgrade", "head"], {"MIGRATION_DATABASE_URL": owner_url(ID_DB)})
    run(
        ["db/provision.py", "identity"],
        {"MIGRATION_DATABASE_URL": owner_url(ID_DB), "IDENTITY_SVC_PASSWORD": PASSWORDS["identity_svc"]},
    )
    run(["-m", "alembic", "-c", "db/monitoring/alembic.ini", "upgrade", "head"], {"MIGRATION_DATABASE_URL": owner_url(MON_DB)})
    run(
        ["db/provision.py", "monitoring"],
        {
            "MIGRATION_DATABASE_URL": owner_url(MON_DB),
            "MONITORS_SVC_PASSWORD": PASSWORDS["monitors_svc"],
            "CHECKER_SVC_PASSWORD": PASSWORDS["checker_svc"],
            "NOTIFIER_SVC_PASSWORD": PASSWORDS["notifier_svc"],
        },
    )


def owner_exec(db: str, sql: str):
    with psycopg.connect(owner_url(db), autocommit=True) as c:
        return c.execute(sql).fetchall() if sql.lstrip().lower().startswith("select") else c.execute(sql)


def owner_query(db: str, sql: str, params=None):
    with psycopg.connect(owner_url(db), autocommit=True) as c:
        return c.execute(sql, params).fetchall()


@pytest.fixture
def stack(databases):
    """Everything wired together. Returns a namespace with the service modules, clients and a mailer box."""
    from checker_service import config as ccfg
    from fastapi.testclient import TestClient
    from identity_service import config as icfg
    from monitors_service import config as mcfg
    from notifier_service import config as ncfg
    from pulsewatch_common import internal

    owner_exec(ID_DB, "truncate users, login_tokens, sessions, rate_events restart identity cascade")
    owner_exec(
        MON_DB,
        "truncate monitors, checks, incidents, check_rollups, rate_events, scheduler_state, outbox restart identity cascade",
    )

    common = dict(SITE_URL=ORIGIN, COOKIE_SECURE=False)
    icfg.set_settings(
        icfg.IdentitySettings(
            DATABASE_URL=role_url("identity_svc", ID_DB),
            INTERNAL_BASE_URL=BASE,
            EDGE_KEY_IDENTITY_NOTIFIER=KEYS["IDENTITY_NOTIFIER"],
            EDGE_KEY_IDENTITY_MONITORS=KEYS["IDENTITY_MONITORS"],
            **common,
        )
    )
    mcfg.set_settings(
        mcfg.MonitorsSettings(
            DATABASE_URL=role_url("monitors_svc", MON_DB),
            INTERNAL_BASE_URL=BASE,
            EDGE_KEY_IDENTITY_MONITORS=KEYS["IDENTITY_MONITORS"],
            **common,
        )
    )
    ccfg.set_settings(
        ccfg.CheckerSettings(
            DATABASE_URL=role_url("checker_svc", MON_DB),
            CRON_SECRET="cronsecret",
            INTERNAL_BASE_URL=BASE,
            EDGE_KEY_CHECKER_NOTIFIER=KEYS["CHECKER_NOTIFIER"],
            REPUTATION_DEV_STUB=True,
            RETRY_GAP_SECONDS=0.05,
            CHECK_INTERVAL_SECONDS=1,
            **common,
        )
    )
    ncfg.set_settings(
        ncfg.NotifierSettings(
            DATABASE_URL=role_url("notifier_svc", MON_DB),
            INTERNAL_BASE_URL=BASE,
            EDGE_KEY_IDENTITY_NOTIFIER=KEYS["IDENTITY_NOTIFIER"],
            EDGE_KEY_CHECKER_NOTIFIER=KEYS["CHECKER_NOTIFIER"],
            **common,
        )
    )

    from checker_service.database import db as cdb
    from identity_service.database import db as idb
    from monitors_service.database import db as mdb
    from notifier_service.database import db as ndb

    for d in (cdb, idb, mdb, ndb):
        d.reset()

    from identity_service.main import create_app as identity_app
    from monitors_service import auth as mauth
    from monitors_service.main import create_app as monitors_app
    from notifier_service import mailer
    from notifier_service.main import create_app as notifier_app

    mauth._CACHE.clear()

    box = mailer.Mailer(keep=True)
    mailer.set_mailer(box)

    clients = {
        "identity": TestClient(identity_app(), base_url=BASE),
        "monitors": TestClient(monitors_app(), base_url=BASE),
        "notifier": TestClient(notifier_app(), base_url=BASE),
    }
    internal.register_test_client(BASE, Router(clients))

    class NS:
        pass

    ns = NS()
    ns.mail = box
    ns.clients = clients
    ns.gateway = Gateway(clients)
    ns.new_gateway = lambda: Gateway(clients)
    yield ns
    internal.clear_test_clients()
    for d in (cdb, idb, mdb, ndb):
        d.reset()


class Router:
    """Stands in for the production routing table: sends /internal/<service>/... to that service."""

    def __init__(self, clients):
        self.clients = clients

    def request(self, method, path, **kw):
        service = path.split("/")[2]
        return self.clients[service].request(method, path, **kw)


class Gateway:
    """A browser: routes /api paths to the right service like the production gateway and keeps cookies."""

    def __init__(self, clients):
        self.clients, self.cookies = clients, {}

    def _target(self, path):
        if path.startswith(("/api/auth", "/api/me")):
            return self.clients["identity"]
        return self.clients["monitors"]

    def request(self, method, path, origin=ORIGIN, **kw):
        headers = dict(kw.pop("headers", {}))
        if origin:
            headers.setdefault("Origin", origin)
        c = self._target(path)
        c.cookies.clear()
        for k, v in self.cookies.items():
            c.cookies.set(k, v)
        r = c.request(method, path, headers=headers, **kw)
        for k in r.cookies:
            self.cookies[k] = r.cookies[k]
        if (
            "set-cookie" in r.headers
            and 'pw_session=""' in r.headers["set-cookie"]
            or "Max-Age=0" in r.headers.get("set-cookie", "")
        ):
            self.cookies.pop("pw_session", None)
        return r

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def patch(self, path, **kw):
        return self.request("PATCH", path, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)


def sign_in(stack, gw=None, email="pratham@gmail.com"):
    gw = gw or stack.gateway
    r = gw.post("/api/auth/request", json={"email": email})
    assert r.status_code == 200, r.text
    link = stack.mail.outbox[-1]["text"].split("token=")[1].split()[0]
    r = gw.post("/api/auth/verify", json={"token": link})
    assert r.status_code == 200, r.text
    return link


@pytest.fixture
def fake_dns(monkeypatch):
    """Names resolve to a public IP unless they start with 'private' (10.0.0.1) or 'meta' (169.254.169.254)."""
    from pulsewatch_common import netguard

    table = {}

    async def fake(self, host, port, **kw):
        ip = table.get(host) or (
            "10.0.0.1" if host.startswith("private") else "169.254.169.254" if host.startswith("meta") else "93.184.216.34"
        )
        if host.startswith("nxdomain"):
            raise socket.gaierror("nope")
        return [(socket.AF_INET, 1, 6, "", (ip, port))]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", fake)
    monkeypatch.setattr(netguard, "_use_loop_resolver", True)
    return table
