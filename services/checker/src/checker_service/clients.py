import logging

from pulsewatch_common.internal import ServiceClient

from .config import get_settings

log = logging.getLogger("checker")


def notifier(timeout: float = 45.0) -> ServiceClient:
    s = get_settings()
    return ServiceClient("notifier", "checker", s.internal_base, s.EDGE_KEY_CHECKER_NOTIFIER, timeout=timeout)


def flush_notifier(budget_seconds: int) -> int:
    """Ask the notifier to deliver queued alerts. Returns how many it sent."""
    r = notifier(timeout=budget_seconds + 5).request("POST", "/internal/notifier/v1/flush", {"budget_seconds": budget_seconds})
    if r.status_code >= 300:
        log.error("notifier flush failed: %s", r.status_code)
        return 0
    return int(r.json().get("sent", 0))
