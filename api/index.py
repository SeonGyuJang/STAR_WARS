"""Vercel entry point: the dashboard as one Python function (WSGI app `app`).

Runs (collecting, reading, card rendering) do not happen here - they are queued
and done by the GitHub Actions worker (see paperagent/jobs.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from paperagent import create_app  # noqa: E402

app = create_app(start_scheduler=False)
