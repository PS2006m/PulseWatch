from pulsewatch_common.internal import ServiceClient

from .config import get_settings


def notifier() -> ServiceClient:
    s = get_settings()
    return ServiceClient("notifier", "identity", s.internal_base, s.EDGE_KEY_IDENTITY_NOTIFIER, timeout=10.0)


def monitors() -> ServiceClient:
    s = get_settings()
    return ServiceClient("monitors", "identity", s.internal_base, s.EDGE_KEY_IDENTITY_MONITORS)
