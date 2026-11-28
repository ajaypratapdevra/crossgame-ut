"""Vercel entry point: exposes the demo's ASGI app as ``app``.

Depending on how the platform routes a request, the app may see the original path ("/", "/health")
or the function path ("/api/index/..."). A tiny wrapper strips the function prefix so both work.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crossgame_ut.demo.app import create_demo_app  # noqa: E402

_inner = create_demo_app()
_PREFIXES = ("/api/index", "/index")


async def app(scope, receive, send):
    if scope["type"] in ("http", "websocket"):
        path = scope.get("path", "/")
        for prefix in _PREFIXES:
            if path == prefix or path.startswith(prefix + "/"):
                path = path[len(prefix):] or "/"
                scope = {**scope, "path": path, "raw_path": path.encode()}
                break
    await _inner(scope, receive, send)