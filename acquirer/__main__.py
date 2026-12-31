"""Run the simulator as a server.

    python -m acquirer --port 8080
"""

from __future__ import annotations

import argparse

from .api import Api, serve
from .store import Store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the fake acquirer API.")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    server = serve(Api(Store()), port=args.port, host=args.host)
    host, port = server.server_address[:2]
    print(f"acquirer simulator listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
