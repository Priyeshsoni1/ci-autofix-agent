"""Vercel Python function entry point.

Every request under /api/* is rewritten to this function (see vercel.json) and
served by the FastAPI app that lives in /backend.
"""

import os
import sys

BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from app.main import app  # noqa: E402,F401
