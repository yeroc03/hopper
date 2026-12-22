"""The hopper-web command: the web UI image's entry point.

    hopper-web [--root DIR] [--port N] [--bind ADDR] [--read-only]
    hopper-web --health [--port N]        exit 0 if the UI answers (Docker's healthcheck)

The container starts as root and becomes PUID:PGID before it serves, the
same way a hopper does (``hopper.user``), because every request it leaves in
a hopper's data folder must belong to the user that hopper runs as. It
refuses to serve as root: it's the one part of hopper on the network.

The port inside the container is 8380. To reach it on another port, publish
it there (``ports: ["9000:8380"]``) rather than changing ``--port``: the
image's healthcheck asks 8380.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional

from hopper import user

from . import __version__, server


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hopper-web",
                                description="hopper's web UI: one page for a group of hoppers.")
    p.add_argument("--root", type=Path, default=Path("/hoppers"),
                   help="the group's folder, with <hopper>/data/hopper.db inside "
                        "(default /hoppers)")
    p.add_argument("--port", type=int, default=server.DEFAULT_PORT,
                   help=f"the port to listen on (default {server.DEFAULT_PORT})")
    p.add_argument("--bind", default="0.0.0.0", help="the address to listen on (default all)")
    p.add_argument("--read-only", action="store_true",
                   help="show everything, change nothing (no buttons, no requests)")
    p.add_argument("--yard", default=os.environ.get("YARD_URL", ""), metavar="URL",
                   help="hopper-yard's address, for a link to this group's stack there "
                        "(default: YARD_URL from the environment; none: no link)")
    p.add_argument("--health", action="store_true",
                   help="don't serve: exit 0 if the UI on --port answers, else 1")
    p.add_argument("--version", action="version", version=f"hopper-web {__version__}")
    return p


def health(port: int) -> int:
    """Ask the running UI whether it's well: its /api/health, on this machine."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=10) as r:
            json.loads(r.read())
        return 0
    except urllib.error.HTTPError as exc:
        print(f"hopper-web answered {exc.code}: {exc.read().decode(errors='replace')}",
              file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"hopper-web isn't answering on port {port}: {exc}", file=sys.stderr)
    return 1


def become_user() -> Optional[str]:
    """As root: become PUID:PGID. Returns what's wrong, if anything."""
    if os.getuid() != 0:
        return None
    try:
        who = user.wanted(os.environ)
    except user.UserError as exc:
        return str(exc)
    if who is None:
        return ("PUID isn't set, and hopper-web won't serve as root: set PUID and PGID to the "
                "user the hoppers run as (id <user> on the NAS), so its requests are theirs")
    user.become(*who)
    return None


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.health:
        return health(args.port)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(message)s")
    problem = become_user()
    if problem:
        print(f"hopper-web: {problem}", file=sys.stderr)
        return 2
    return server.serve(args.root, args.bind, args.port, read_only=args.read_only, yard=args.yard)
