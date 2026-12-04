"""Vercel entry point: the monitors service, as its own isolated function."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from monitors_service.main import app  # noqa: E402,F401
