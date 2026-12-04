"""The web UI's server: a JSON API over the group, and the page that uses it.

``App`` answers one request at a time and knows nothing about sockets (the
tests call it directly); ``serve`` puts it behind the standard library's
threading HTTP server. Every request opens what it reads afresh, so a hopper
added to the group shows up on the next refresh, and nothing is shared
between threads.

    GET  /                                        the page (static/index.html)
    GET  /api/health                              the server is up and can see the group's
                                                  folder (the image's healthcheck); reads
                                                  no database
    GET  /api/summary                             what every page's header shows: the title,
                                                  the version, how many files wait for you
    GET  /api/board                               every hopper's status, the lanes, problems,
                                                  the latest events
    GET  /api/unprocessed[?hopper=NAME]           every file waiting in the hoppers' unprocessed
                                                  folders, by hopper and job, with its path
    GET  /api/activity?hopper=&limit=             the group's history, merged
    GET  /api/hoppers/NAME                        one hopper: status, waiting, jobs, leftovers
    GET  /api/hoppers/NAME/jobs?kind=&before=     a page of jobs (kind job or dry)
    GET  /api/hoppers/NAME/history?job=&before=   its history
    GET  /api/hoppers/NAME/jobs/JOB               a job in full, each file's trail; a dry
                                                  run's report
    GET  /api/hoppers/NAME/jobs/JOB/log?tail=     its log
    GET  /api/hoppers/NAME/follow?job=&path=&kind=  one file's way through the pipelines
    POST /api/hoppers/NAME/requests               {"action": ..., fields}: a request, as the
                                                  CLI makes them (hopper.inbox); waits a few
                                                  seconds for the answer, else 202 and its id
    GET  /api/hoppers/NAME/requests/ID            the answer, once there is one

Changing anything is a POST with the header ``X-Hopper: web`` and a JSON
body: a browser won't send that header across sites without asking, so
another page can't make your browser revert a job. Nor can another page show
this one in a frame and trick a click on it (``frame-ancestors 'none'``), and
the page runs only its own script (``Content-Security-Policy``), so a file
name can never be a script, however it's written. ``--read-only`` refuses
every POST, and the page shows no buttons.

A hopper whose database is newer than this code (``group.NewerError``) is
answered with 409 and the reason, for reading and asking alike.
"""
from __future__ import annotations

import json
import logging
import re
import signal
import sqlite3
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .. import __version__, group, inbox, view
from ..db import SCHEMA_VERSION, DatabaseError

log = logging.getLogger("hopper.web")

STATIC = Path(__file__).with_name("static")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2",
         ".txt": "text/plain; charset=utf-8"}
STATIC_FOLDERS = ("", "fonts")
NAME = r"[a-z0-9][a-z0-9_-]{0,31}"
JOB = r"[a-z0-9][a-z0-9_-]{0,63}"
REQUEST_ID = re.compile(r"^[0-9]{8}T[0-9]{6}-[0-9a-f]{6}$")
DEFAULT_ROOT = Path("/hoppers")    # where the image mounts a group unless told otherwise
MAX_BODY = 1 << 20
WAIT_SECONDS = 8.0
DEFAULT_PORT = 8380

# Sent with everything. The page's markup uses style attributes, hence 'unsafe-inline'
# for styles only: scripts come from shapes.js and app.js alone.
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'self'",
}


@dataclass
class Response:
    status: int
    body: bytes
    type: str = "application/json"

    @classmethod
    def json(cls, data: Any, status: int = 200) -> "Response":
        return cls(status, json.dumps(data, sort_keys=True, default=str).encode())

    @classmethod
    def error(cls, status: int, message: str) -> "Response":
        return cls.json({"error": message}, status)


class App:
    def __init__(self, root: Path, read_only: bool = False, wait_seconds: float = WAIT_SECONDS,
                 clock: Callable[[], float] = time.time, yard: Optional[str] = None):
        self.root = Path(root)
        self.read_only = read_only
        self.yard = yard_link(yard, self.root.name)
        self.wait_seconds = wait_seconds
        self.clock = clock
        self.routes = [
            ("GET", r"/api/health", self.health),
            ("GET", r"/api/summary", self.summary),
            ("GET", r"/api/board", self.board),
            ("GET", r"/api/unprocessed", self.unprocessed),
            ("GET", r"/api/activity", self.activity),
            ("GET", rf"/api/hoppers/(?P<name>{NAME})", self.hopper),
            ("GET", rf"/api/hoppers/(?P<name>{NAME})/jobs", self.jobs),
            ("GET", rf"/api/hoppers/(?P<name>{NAME})/history", self.history),
            ("GET", rf"/api/hoppers/(?P<name>{NAME})/jobs/(?P<job>{JOB})", self.job),
            ("GET", rf"/api/hoppers/(?P<name>{NAME})/jobs/(?P<job>{JOB})/log", self.log),
            ("GET", rf"/api/hoppers/(?P<name>{NAME})/follow", self.follow),
            ("POST", rf"/api/hoppers/(?P<name>{NAME})/requests", self.request),
            ("GET", rf"/api/hoppers/(?P<name>{NAME})/requests/(?P<rid>[^/]+)", self.answer),
        ]

    # -- dispatch ---------------------------------------------------------------------------

    def handle(self, method: str, target: str, headers: Dict[str, str],
               body: bytes = b"") -> Response:
        url = urlsplit(target)
        path = unquote(url.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if method == "GET" and not path.startswith("/api/"):
            return self.static(path)
        for verb, pattern, func in self.routes:
            m = re.fullmatch(pattern, path)
            if m is None:
                continue
            if verb != method:
                return Response.error(405, f"{method} isn't allowed here")
            try:
                return func(query=query, headers=headers, body=body, **m.groupdict())
            except LookupError as exc:
                return Response.error(404, str(exc))
            except group.NewerError as exc:
                return Response.error(409, str(exc))
            except (DatabaseError, sqlite3.Error) as exc:
                return Response.error(503, f"can't read the database: {exc}")
            except Exception as exc:                   # a page must never take the server down
                log.exception("%s %s", method, target)
                return Response.error(500, f"{type(exc).__name__}: {exc}")
        return Response.error(404, f"nothing at {path}")

    def static(self, path: str) -> Response:
        """The page's own files: static/ and static/fonts/, nothing else."""
        rel = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
        folder, _, name = rel.rpartition("/")
        if folder not in STATIC_FOLDERS or not name or name.startswith(".") or \
                Path(name).suffix not in TYPES:
            return Response.error(404, f"nothing at {path}")
        try:
            data = (STATIC / rel).read_bytes()
        except OSError:
            return Response.error(404, f"nothing at {path}")
        return Response(200, data, TYPES[Path(name).suffix])

    # -- helpers ----------------------------------------------------------------------------

    def group(self) -> group.Group:
        return group.load(self.root)

    @property
    def title(self) -> str:
        """hopper (media): the group is named after its folder. Mount it at the path it has
        on the NAS (…/hopper/media) and that's its name; at the image's /hoppers, the folder
        says nothing, so the title is just hopper."""
        return "hopper" if self.root == DEFAULT_ROOT else f"hopper ({self.root.name})"

    def member(self, g: group.Group, name: str) -> group.Member:
        m = g.get(name)
        if m is None:
            raise LookupError(f"no hopper called {name} in {self.root}")
        return m

    @staticmethod
    def number(query: Dict[str, str], key: str, default: Optional[int] = None,
               most: int = 1000) -> Optional[int]:
        raw = query.get(key)
        if raw is None or raw == "":
            return default
        try:
            return max(1, min(most, int(raw)))
        except ValueError:
            return default

    # -- reading ----------------------------------------------------------------------------

    def health(self, **_) -> Response:
        data = {"ok": self.root.is_dir(), "version": __version__, "schema": SCHEMA_VERSION,
                "root": str(self.root), "read_only": self.read_only}
        if not data["ok"]:
            data["error"] = f"{self.root} isn't a folder: mount the group's folder there"
        return Response.json(data, 200 if data["ok"] else 503)

    def summary(self, **_) -> Response:
        g = self.group()
        return Response.json({"title": self.title, "group": g.name, "root": str(self.root),
                              "version": __version__, "read_only": self.read_only,
                              "hoppers": sorted(g.members),
                              "unprocessed": group.unprocessed_count(g), "yard": self.yard})

    def board(self, **_) -> Response:
        data = group.board(self.group(), self.clock())
        data.update({"read_only": self.read_only, "version": __version__, "title": self.title})
        return Response.json(data)

    def unprocessed(self, query, **_) -> Response:
        g = self.group()
        name = query.get("hopper") or None
        if name:
            self.member(g, name)
        data = group.unprocessed(g, hopper=name)
        data.update({"group": g.name, "read_only": self.read_only})
        return Response.json(data)

    def activity(self, query, **_) -> Response:
        g = self.group()
        data = group.activity(g, limit=self.number(query, "limit", 80, 500),
                              hopper=query.get("hopper") or None)
        data["group"] = g.name
        return Response.json(data)

    def hopper(self, name, **_) -> Response:
        g = self.group()
        m = self.member(g, name)
        with m.open() as h:
            data = {
                "status": view.status(h, self.clock()),
                "waiting": view.waiting(h),
                "jobs": view.jobs(h, kind="job", limit=25),
                "dry_runs": view.jobs(h, kind="dry", limit=10),
                "unprocessed": view.unprocessed(h, limit=25),
            }
        data["upstream"] = [u.name for u, _q in group.upstream(g, m)]
        data["downstream"] = [d.name for d, _q in group.downstream(g, m)]
        data["read_only"] = self.read_only
        data["group"] = g.name
        return Response.json(data)

    def jobs(self, name, query, **_) -> Response:
        m = self.member(self.group(), name)
        kind = query.get("kind") if query.get("kind") in ("job", "dry") else "job"
        with m.open() as h:
            return Response.json(view.jobs(h, kind=kind, limit=self.number(query, "limit", 25, 200),
                                           before=self.number(query, "before", None, 1 << 62)))

    def history(self, name, query, **_) -> Response:
        m = self.member(self.group(), name)
        with m.open() as h:
            return Response.json(view.history(h, job_name=query.get("job") or None,
                                              limit=self.number(query, "limit", 60, 500),
                                              before=self.number(query, "before", None, 1 << 62)))

    def job(self, name, job, **_) -> Response:
        g = self.group()
        m = self.member(g, name)
        with m.open() as h:
            data = view.job(h, job)
            if data is None:
                raise LookupError(f"{name} has no job {job}")
            report = view.report(h, job) if data["kind"] == "dry" else None
            events = view.history(h, job_name=data["name"], limit=100)["events"]
        return Response.json({"job": data, "report": report, "history": events,
                              "trail": group.trail(g, m, data),
                              "hopper": {"name": m.name, "input": m.input, "output": m.output,
                                         "unprocessed": m.unprocessed},
                              "read_only": self.read_only, "group": g.name})

    def log(self, name, job, query, **_) -> Response:
        m = self.member(self.group(), name)
        with m.open() as h:
            data = view.log(h, job, tail=self.number(query, "tail", 400, 100000) or 0)
        if data is None:
            raise LookupError(f"{name} has no job {job}")
        return Response.json(data)

    def follow(self, name, query, **_) -> Response:
        g = self.group()
        self.member(g, name)
        if not query.get("job") or not query.get("path"):
            return Response.error(400, "follow needs job and path")
        kind = "extra" if query.get("kind") == "extra" else "file"
        return Response.json({"steps": group.follow(g, name, query["job"], query["path"], kind)})

    # -- asking -----------------------------------------------------------------------------

    def request(self, name, headers, body, **_) -> Response:
        if self.read_only:
            return Response.error(403, "this web UI is read-only")
        if (headers.get("x-hopper") or "") != "web":
            return Response.error(403, "requests come from hopper's own page (X-Hopper: web)")
        if len(body) > MAX_BODY:
            return Response.error(413, "too big")
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return Response.error(400, "the body isn't JSON")
        if not isinstance(data, dict):
            return Response.error(400, "the body must be a JSON object")
        m = self.member(self.group(), name)
        m.check()                                     # a newer hopper: 409, and why
        action = data.pop("action", None)
        for key in ("id", "v", "by", "at"):           # the server's own
            data.pop(key, None)
        folder = m.data_dir / "requests"
        try:
            rid = inbox.submit(folder, action, by="web", **data)
        except inbox.RequestError as exc:
            return Response.error(400, str(exc))
        except OSError as exc:
            return Response.error(500, f"can't leave the request in {folder}: {exc.strerror}")
        answer = inbox.wait(folder, rid, seconds=self.wait_seconds) if self.wait_seconds else None
        if answer is None:
            return Response.json({"id": rid, "pending": True,
                                  "message": f"{name} hasn't answered yet: is it running? The "
                                             "request stays queued until it does."}, 202)
        return Response.json(answer)

    def answer(self, name, rid, **_) -> Response:
        if not REQUEST_ID.match(rid):
            return Response.error(404, "no such request")
        m = self.member(self.group(), name)
        found = inbox.wait(m.data_dir / "requests", rid, seconds=0)
        if found is None:
            return Response.json({"id": rid, "pending": True}, 202)
        return Response.json(found)


# -- HTTP ---------------------------------------------------------------------------------------

def yard_link(yard: Optional[str], group_name: str) -> Optional[str]:
    """Where this group's stack is in hopper-yard, the editor its compose file
    comes from: hopper-yard's address (YARD_URL) and the stack's name, which is
    the group's folder's (<hoppers>/<stack>). Only an http(s) address: it's a
    link on the page."""
    yard = (yard or "").strip().rstrip("/")
    if not yard or urlsplit(yard).scheme not in ("http", "https") or not urlsplit(yard).netloc:
        return None
    return f"{yard}/#{quote(group_name)}" if group_name and group_name != "hoppers" else f"{yard}/"


def handler_for(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"hopper-web/{__version__}"

        def _respond(self, method: str) -> None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0:
                r = Response.error(400, "a bad Content-Length")
            else:
                body = self.rfile.read(min(length, MAX_BODY + 1)) if length else b""
                headers = {k.lower(): v for k, v in self.headers.items()}
                r = app.handle(method, self.path, headers, body)
            self.send_response(r.status)
            self.send_header("Content-Type", r.type)
            self.send_header("Content-Length", str(len(r.body)))
            for name, value in HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(r.body)

        def do_GET(self) -> None:
            self._respond("GET")

        def do_POST(self) -> None:
            self._respond("POST")

        def log_message(self, fmt: str, *args) -> None:
            log.debug("%s " + fmt, self.address_string(), *args)
    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True


def make_server(root: Path, bind: str, port: int, read_only: bool = False,
                yard: Optional[str] = None) -> Tuple[Server, App]:
    app = App(root, read_only=read_only, yard=yard)
    return Server((bind, port), handler_for(app)), app


def serve(root: Path, bind: str = "0.0.0.0", port: int = DEFAULT_PORT,
          read_only: bool = False, yard: Optional[str] = None) -> int:
    """Serve the group's UI until SIGTERM (docker stop) or SIGINT."""
    root = Path(root)
    if not root.is_dir():
        log.error("%s isn't a folder: mount the group's folder there (see docs/web.md)", root)
        return 2
    try:
        server, _app = make_server(root, bind, port, read_only, yard)
    except OSError as exc:
        log.error("can't listen on %s:%d: %s", bind, port, exc.strerror)
        return 2

    def stop(signum, frame) -> None:
        # shutdown() waits for serve_forever, which runs in this (the main) thread.
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    g = group.load(root)
    found = [m.name for m in g.members.values()]
    log.info("hopper-web %s on http://%s:%d for %s (%s)%s", __version__, bind, port, root,
             ", ".join(found) or "no hoppers yet", ", read-only" if read_only else "")
    for problem in g.problems:
        log.warning("%s", problem["message"])
    try:
        server.serve_forever()
    finally:
        server.server_close()
    log.info("stopped")
    return 0
