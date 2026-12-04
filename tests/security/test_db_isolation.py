"""Least-privilege database roles and row-level security, tested with the real service roles."""

import psycopg
import pytest

from conftest import ID_DB, MON_DB, role_url
from testkit import make_monitor, q_id, q_mon


def conn(role, db):
    return psycopg.connect(role_url(role, db), autocommit=True)


def scoped(role, user_id):
    """A connection pinned to one user, exactly like the monitors service does per request."""
    c = psycopg.connect(role_url(role, MON_DB))
    c.execute("select set_config('app.user_id', %s, true)", (user_id,))
    return c


@pytest.fixture
def two_users(stack):
    a = make_monitor(user_id="alice", name="alice-site", url="https://a.example.com/")
    b = make_monitor(user_id="bob", name="bob-site", url="https://b.example.com/")
    q_mon("insert into checks (monitor_id, at, ok) values (%s, now(), true), (%s, now(), false)", (a, b))
    q_mon(
        "insert into outbox (user_id, subject, body, kind, created_at, attempts, next_attempt_at) values "
        "('alice','a','b','other',now(),0,now()), ('bob','a','b','other',now(),0,now())"
    )
    return a, b


def test_monitors_role_sees_nothing_without_a_user(two_users):
    with conn("monitors_svc", MON_DB) as c:
        for table in ("monitors", "checks", "outbox"):
            assert c.execute(f"select count(*) from {table}").fetchone()[0] == 0


def test_monitors_role_sees_only_its_own_users_rows_even_without_a_where_clause(two_users):
    with scoped("monitors_svc", "alice") as c:
        assert [r[0] for r in c.execute("select name from monitors")] == ["alice-site"]
        assert c.execute("select count(*) from checks").fetchone()[0] == 1
        assert c.execute("select count(*) from outbox").fetchone()[0] == 1


def test_monitors_role_cannot_touch_another_users_rows(two_users):
    a, b = two_users
    with scoped("monitors_svc", "alice") as c:
        assert c.execute("update monitors set name='pwned' where id=%s", (b,)).rowcount == 0
        assert c.execute("delete from monitors where id=%s", (b,)).rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(
                "insert into monitors (id, user_id, name, url, state_since, created_at) values "
                "('x','bob','n','https://e.example.com/',now(),now())"
            )
    assert q_mon("select name from monitors where id=%s", (b,))[0][0] == "bob-site"


def test_global_cap_function_is_the_only_way_to_count_everyone(two_users):
    with scoped("monitors_svc", "alice") as c:
        assert c.execute("select global_monitor_count()").fetchone()[0] == 2


def test_checker_cannot_change_who_owns_a_site_or_what_it_is_called(two_users):
    a, _ = two_users
    with conn("checker_svc", MON_DB) as c:
        assert c.execute("update monitors set state='UP' where id=%s", (a,)).rowcount == 1  # it may record results
        for column, value in (("url", "'https://evil.example/'"), ("user_id", "'bob'"), ("name", "'x'"), ("paused", "true")):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"update monitors set {column}={value} where id=%s", (a,))


def test_checker_can_queue_alerts_but_never_read_them(two_users):
    with conn("checker_svc", MON_DB) as c:
        c.execute(
            "insert into outbox (user_id, subject, body, kind, created_at, attempts, next_attempt_at) "
            "values ('alice','s','b','other',now(),0,now())"
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select body from outbox")


def test_notifier_can_deliver_but_not_read_results_or_change_state(two_users):
    a, _ = two_users
    with conn("notifier_svc", MON_DB) as c:
        assert c.execute("select count(*) from outbox").fetchone()[0] == 2
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select * from checks")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select url from monitors")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("update monitors set state='UP' where id=%s", (a,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("update outbox set body='tampered'")


@pytest.mark.parametrize(
    "role, db", [("monitors_svc", ID_DB), ("checker_svc", ID_DB), ("notifier_svc", ID_DB), ("identity_svc", MON_DB)]
)
def test_services_cannot_even_connect_to_the_other_database(databases, role, db):
    """The checker (which touches untrusted sites) cannot reach accounts, sessions or e-mail addresses."""
    with pytest.raises(psycopg.OperationalError):
        conn(role, db)


def test_roles_are_plain_login_roles(databases):
    rows = q_id("select rolname, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls from pg_roles where rolname like '%_svc'")
    assert {r[0] for r in rows} == {"identity_svc", "monitors_svc", "checker_svc", "notifier_svc"}
    assert all(r[1:] == (False, False, False, False) for r in rows)
