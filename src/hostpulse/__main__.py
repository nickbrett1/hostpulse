"""Entry point for hostpulse (python -m hostpulse).

Serves two paths from the last completed poll:

- `/healthz`  - the container healthcheck; says the *server* is alive and makes
                no claim about the hosts, so a box being down never restarts us.
- `/hosts.json` - the snapshot pixeldash's Hostpulse screen reads:
                `{"generated_at": "...", "hosts": [{"name", "cpu_pct", "up"}]}`.

`--once` polls every host once, prints the snapshot and exits (handy for
checking an address by hand); the served paths are what the container uses.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .poller import DEFAULT_HOSTS, Poller, parse_hosts, parse_interval

DEFAULT_PORT = int(os.environ.get("HOSTPULSE_PORT", os.environ.get("PORT", 8792)))
HEALTH_PATH = "/healthz"
HOSTS_PATH = "/hosts.json"


class _Handler(BaseHTTPRequestHandler):
    """Answer the two paths hostpulse serves; 404 everything else."""

    poller: Poller

    def do_GET(self):  # noqa: N802 - the name is fixed by BaseHTTPRequestHandler
        path = self.path.split("?", 1)[0]
        if path == HEALTH_PATH:
            self._json(b'{"status": "ok"}')
        elif path == HOSTS_PATH:
            self._json(json.dumps(self.poller.snapshot()).encode())
        else:
            self.send_error(404)

    def _json(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        """Keep the default one-line-per-request stderr logging quiet."""


def make_handler(poller: Poller) -> type[_Handler]:
    """Bind one poller to a subclass, so it is reachable from the handler."""

    class Handler(_Handler):
        pass

    Handler.poller = poller
    return Handler


def build_poller(args: argparse.Namespace) -> Poller:
    spec = args.hosts or os.environ.get("HOSTPULSE_HOSTS", DEFAULT_HOSTS)
    raw_interval = (
        args.interval
        if args.interval is not None
        else os.environ.get("HOSTPULSE_INTERVAL")
    )
    interval = parse_interval(None if raw_interval is None else str(raw_interval))
    return Poller(parse_hosts(spec), interval=interval)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hostpulse",
        description="Serves per-host CPU percentages for the pixel panel.",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="Transport to serve on (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Bind address for streamable-http (default: 0.0.0.0).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Port for streamable-http (default: {DEFAULT_PORT}).",
    )
    parser.add_argument(
        "--hosts",
        default="",
        help=(
            "Comma separated hosts, `name`, `name=address` or `name=local` "
            f"(default: {DEFAULT_HOSTS})."
        ),
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="Seconds between polls (default: HOSTPULSE_INTERVAL or 30).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Poll once, print /hosts.json and exit.",
    )
    return parser


def serve_http(host: str, port: int, poller: Poller) -> None:
    poller.start()
    server = ThreadingHTTPServer((host, port), make_handler(poller))
    print(f"serving http://{host}:{port}{HEALTH_PATH} and {HOSTS_PATH}", flush=True)
    try:
        server.serve_forever()
    finally:
        poller.stop()


def main() -> int:
    args = build_parser().parse_args()
    poller = build_poller(args)
    if args.once:
        print(json.dumps(poller.poll_once(), indent=2))
        return 0
    if args.transport == "streamable-http":
        serve_http(args.host, args.port, poller)
        return 0
    print(f"{__package__} is installed and importable.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
