"""Alert e-mail texts. Pure formatting: the checker builds the words, the notifier only delivers them."""

from datetime import UTC, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def fmt_time(dt: datetime) -> str:
    dt = dt.astimezone(UTC)
    return f"{dt.astimezone(IST):%Y-%m-%d %H:%M:%S} IST / {dt:%H:%M:%S} UTC"


def fmt_duration(seconds: float) -> str:
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    parts = [f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else "", f"{s}s" if (s or not (d or h or m)) else ""]
    return " ".join(p for p in parts if p)


def down_message(name, url, when, reason, dash):
    return (
        f"DOWN: {name}",
        f"{name} appears to be down.\n\nAddress: {url}\nDetected: {fmt_time(when)}\nWhat failed: {reason}\n\nDashboard: {dash}\n",
    )


def recovered_message(name, url, when, outage_seconds, dash):
    return (
        f"Recovered: {name}",
        f"{name} is back up.\n\nAddress: {url}\nRecovered: {fmt_time(when)}\nOutage lasted: {fmt_duration(outage_seconds)}\n\n"
        f"Dashboard: {dash}\n",
    )


def flapping_message(name, url, dash):
    return (
        f"Flapping: {name}",
        f"{name} ({url}) changed state more than 4 times in the last hour. Further alerts for it are paused "
        f"until the hour is over.\n\nDashboard: {dash}\n",
    )


def limit_message(limit, dash):
    return (
        "PulseWatch alert limit reached",
        f"You have reached the limit of {limit} alert emails for today. Checks keep running and the dashboard stays "
        f"accurate, but no more alert emails will be sent until tomorrow.\n\nDashboard: {dash}\n",
    )


def suspended_message(name, url, dash):
    return (
        f"Monitoring stopped: {name}",
        f"A security service now flags {url} as unsafe, so PulseWatch has stopped contacting it. "
        f"Delete it from the dashboard if you no longer need it.\n\nDashboard: {dash}\n",
    )
