"""Run the API: ``ut-ledger --db ut_ledger.db --port 8000`` (needs the ``api`` extra)."""

from __future__ import annotations

import argparse
import os


def main() -> None:
    p = argparse.ArgumentParser(prog="ut-ledger")
    p.add_argument("--db", default=os.environ.get("UT_DB", "ut_ledger.db"))
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", default=8000, type=int)
    args = p.parse_args()
    import uvicorn

    from .api import create_app

    if "UT_ADMIN_KEY" not in os.environ:
        print("WARNING: UT_ADMIN_KEY not set, using the insecure development default 'dev-admin-key'.")
    uvicorn.run(create_app(args.db), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
