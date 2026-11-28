"""Vercel entry point: exposes the demo's ASGI app as ``app``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crossgame_ut.demo.app import create_demo_app  # noqa: E402

app = create_demo_app()
