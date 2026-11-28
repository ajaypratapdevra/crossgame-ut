"""``ut-demo``: serve the interactive demo on http://127.0.0.1:8001 (needs the ``api`` extra)."""

from __future__ import annotations

import argparse


def main() -> None:
    p = argparse.ArgumentParser(prog="ut-demo", description="CrossGame-UT interactive demo")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", default=8001, type=int)
    args = p.parse_args()
    import uvicorn

    from .app import create_demo_app

    print(f"Demo running at http://{args.host}:{args.port}")
    uvicorn.run(create_demo_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
