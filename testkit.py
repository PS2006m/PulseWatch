"""Helpers shared by the service tests (importable because the repo root is on sys.path)."""

from datetime import UTC, datetime

import psycopg
from pulsewatch_common.clock import new_id

from conftest import ID_DB, MON_DB, owner_url


def q_mon(sql: str, params=None):
    with psycopg.connect(owner_url(MON_DB), autocommit=True) as c:
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else None


def q_id(sql: str, params=None):
    with psycopg.connect(owner_url(ID_DB), autocommit=True) as c:
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else None


def make_identity_user(email="owner@gmail.com") -> str:
    uid = new_id()
    q_id("insert into users (id, email_norm, created_at) values (%s, %s, now())", (uid, email))
    return uid


def make_monitor(user_id="user-1", name="Site", url="http://127.0.0.1:6800/", state="UNKNOWN", **cols) -> str:
    mid = new_id()
    fields = {
        "id": mid,
        "user_id": user_id,
        "name": name,
        "url": url,
        "state": state,
        "paused": False,
        "state_since": datetime.now(UTC),
        "created_at": datetime.now(UTC),
        "vet_attempts": 0,
        "inconclusive_streak": 0,
    }
    fields.update(cols)
    keys = ", ".join(fields)
    q_mon(f"insert into monitors ({keys}) values ({', '.join(['%s'] * len(fields))})", tuple(fields.values()))
    return mid


def monitor_row(mid: str, *columns: str):
    return q_mon(f"select {', '.join(columns)} from monitors where id = %s", (mid,))[0]
