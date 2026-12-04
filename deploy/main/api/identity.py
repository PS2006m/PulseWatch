"""Vercel entry point: the identity service, as its own isolated function."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from identity_service.main import app  # noqa: E402,F401
