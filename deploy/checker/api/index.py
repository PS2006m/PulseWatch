"""Vercel entry point: the checker, deployed as its own project so it never shares secrets with the rest."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from checker_service.main import app  # noqa: E402,F401
