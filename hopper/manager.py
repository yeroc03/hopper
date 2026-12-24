"""Manager: the long-running loop at the heart of a hopper container.

Before anything else it makes the hopper's folders, takes its workspace's
lock and puts its processor and steps in place (``setup``), trying again
every scan until all three are done. Once a second it:

1. carries out requests from the inbox (``controls``): before its turn, and
   after it for the ones that wait for a ready hopper (``start``, ``revert``);
2. scans the input folder every ``scan_seconds`` (``inventory``), moves the
   current job on (``lifecycle``), or, when files are waiting and the folder
   has been quiet for ``quiet_seconds``, starts the next job;
3. every few minutes, notes the leftovers you've taken out of the
   unprocessed folder by hand (``Post.cleared``);
4. with ``HOPPER_HASH=greedy``, spends a moment hashing files (``hasher``);
5. writes a heartbeat, so ``hopper health`` and the web UI can tell it's alive.

The rules it keeps:

- One job at a time.
- Nothing escapes the loop. The hopper's turn is guarded: an error is
  logged, alerted once, shown as its status, and the hopper rests for
  ``scan_seconds`` before trying again. Under Docker's restart policy an
  exception that ended the loop would become a crash loop.
- The workspace is locked while the manager runs, so two hoppers pointed at
  the same workspace can't trip over each other: the second one says
  "locked" and waits.
- It never creates a share: its folders are created only inside a folder
  that already exists, so a share that isn't mounted shows as "unavailable"
  instead of quietly filling the container's own disk.
- The workspace, output and unprocessed folders must be in one mount, or
  the hopper is "unavailable" too: every job would stop at publishing,
  because files can't be renamed from one mount to another.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import secrets
import signal
import time
from typing import Callable, Dict, Optional

from . import __version__, fsops, given, inbox, scripts
from .setup import SetupError, setup
from .alerts import Alerts
from .config import Config
from .controls import Controls
from .db import Database
from .hasher import Hasher
from .inventory import Inventory
from .lifecycle import Lifecycle
from .model import FileState, JobState
from .spec import resolved

log = logging.getLogger("hopper")

TICK_SECONDS = 1.0
HEARTBEAT_SECONDS = 10.0
CLEARED_CHECK_SECONDS = 300.0     # how often leftovers sorted by hand are looked for
LOCK = ".lock"


class Status:
    """What the hopper is doing, in a word (the state table's status column)."""
    IDLE = "idle"                    # nothing waiting
    SETTLING = "settling"            # files waiting for the folder to be quiet
    RUNNING = "running"              # a job is under way
    PAUSED = "paused"
    NO_SCRIPT = "no script"          # files waiting, but the processor isn't in place
    LOCKED = "locked"                # another hopper holds this workspace
    UNAVAILABLE = "unavailable"      # a folder is missing or can't be read
    ERROR = "error"                  # something went wrong in hopper itself: see the log


def hopper_id(db: Database) -> str:
    """The hopper's own id, made on its first start and kept in its database: tool
    containers are labelled with it, so they're never mistaken for another hopper's."""
    found = db.kv.get("hopper_id")
    if not found:
        found = secrets.token_hex(4)
        db.kv.set("hopper_id", found)
    return found


class Manager:
    def __init__(self, cfg: Config, clock: Callable[[], float] = time.time,
                 env: Optional[Dict[str, str]] = None, alerts: Optional[Alerts] = None,
                 told: Optional[given.Given] = None):
        """told: what the hopper was given (``given.read``), when that was more than env."""
        self.cfg = cfg
        self.told = told or given.Given(dict(os.environ if env is None else env))
        env = self.told.env
        self.clock = clock
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(cfg.database, clock=clock)
        self.id = hopper_id(self.db)
        self.alerts = alerts or Alerts(cfg.name, env, history=self._alert_history)
        self.inventory = Inventory(self.db, cfg, clock)
        self.lifecycle = Lifecycle(cfg, self.db, self.alerts, clock, env, hopper_id=self.id,
                                   beat=self.beat)
        self.hasher = Hasher(self.db, cfg, clock, beat=self.beat)
        self.controls = Controls(cfg, self.db, self.inventory, self.lifecycle,
                                 ready=lambda: self.ready)
        self.lock_fd: Optional[int] = None
        self.ready = False                  # locked and recovered
        self.next_scan = 0.0
        self.next_cleared = 0.0
        self.resting_until = 0.0            # after an error
        self.last_heartbeat = 0.0
        self.last_tidy = 0.0
        self.stopping = False
        self.env = env

    def _alert_history(self, title: str, message: str) -> None:
        self.db.history.add("alert", None, f"{title}: {message}")

    # -- the loop -----------------------------------------------------------------------------

    def start(self) -> None:
        """Record who we are: for status and the web UI, and for the jobs that run from here on."""
        hopper = given.record(self.told)
        item = {key: value for key, value in resolved.item(hopper).items() if key != "docker"}
        self.db.configs.started_with(resolved.line(item), __version__, self.cfg.process.written)
        self.db.kv.set("started_at", self.db.now())
        self.db.history.add("started", None, f"hopper {__version__}, {self.cfg.name} watching "
                            f"{self.cfg.input_dir}")
        for note in self.told.notes:
            self.db.history.add("configured", None, note)
            log.info("%s: %s", self.cfg.name, note)
        # The same, for people and for whoever wants to compare it with what they deployed.
        path = self.cfg.data_dir / given.FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(resolved.write(resolved.Resolved(self.told.stack or self.cfg.name, (hopper,))))
        os.replace(tmp, path)
        log.info("hopper %s (%s) started, watching %s", __version__, self.cfg.name,
                 self.cfg.input_dir)

    def run(self, sleep: Callable[[float], None] = time.sleep) -> None:
        self.start()
        signal.signal(signal.SIGTERM, self._on_signal)
        signal.signal(signal.SIGINT, self._on_signal)
        while not self.stopping:
            self.tick()
            sleep(TICK_SECONDS)
        self.shutdown()

    def _on_signal(self, signum, frame) -> None:
        log.info("stopping (signal %s)", signum)
        self.stopping = True

    def tick(self) -> None:
        self.guard(self.controls.handle_all, True)    # requests that change shares may wait
        if self.clock() >= self.resting_until:
            if self.guard(self.turn):
                self.alerts.clear("error")
        self.guard(self.controls.handle_all)          # those, now the hopper is ready (or not)
        self.guard(self.heartbeat)

    def guard(self, fn, *args) -> bool:
        """Run one part of a tick. An error is logged, alerted and shown; it never escapes."""
        try:
            fn(*args)
            return True
        except Exception as exc:                       # the loop must go on
            log.exception("%s: %s", self.cfg.name, exc)
            self.alerts.raise_("error", "error", f"{type(exc).__name__}: {exc}", kind="failure")
            if fn == self.turn:
                self.db.state.set_status(Status.ERROR, f"{type(exc).__name__}: {exc}")
                self.resting_until = self.clock() + self.cfg.scan_seconds
            return False

    def shutdown(self) -> None:
        self.lifecycle.shutdown()
        self.hasher.close()
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None
        self.db.history.add("stopped")
        self.db.close()

    # -- the hopper's turn --------------------------------------------------------------------

    def turn(self) -> None:
        cfg = self.cfg
        if not self.ready and not self.prepare():
            return
        now = self.clock()
        if now >= self.next_scan:
            self.next_scan = now + cfg.scan_seconds
            result = self.inventory.scan()
            if result.errors:
                self.db.state.set_status(Status.UNAVAILABLE, result.errors[0])
                self.alerts.raise_("unavailable", "can't read the input folder",
                                   "; ".join(result.errors[:3]))
                if not cfg.input_dir.is_dir():
                    return
            else:
                self.alerts.clear("unavailable")

        if now >= self.next_cleared:              # leftovers you've sorted by hand
            self.next_cleared = now + CLEARED_CHECK_SECONDS
            self.lifecycle.post.cleared()

        job = self.db.jobs.active()
        if job:
            self.lifecycle.advance(job)
            job = self.db.jobs.get(job.id)
        if job is None or job.state in JobState.FINISHED:
            job = self.next_job()
        self.update_status(job)
        self.hasher.step()                        # nothing better to do: greedy's turn

    def setup(self) -> Optional[str]:
        """Put the processor and steps in place (see ``setup``). None if it's done, else
        why not."""
        try:
            done = setup(self.cfg, self.env)
        except SetupError as exc:
            return str(exc)
        self.db.configs.in_place(scripts.checksum(scripts.processor(self.cfg).folder),
                                 {"consumes": done.says["consumes"],
                                  "needs_docker": done.says["needs"]["docker"], "commits": done.commits})
        for note in done.notes:
            self.db.history.add("set up", None, note)
            log.info("%s: %s", self.cfg.name, note)
        return None

    def next_job(self):
        """Start the next job, if one is due: a queued dry run first, then real work."""
        queued = self.db.jobs.queued()
        if queued is not None:
            self.lifecycle.advance(queued)
            return self.db.jobs.get(queued.id)
        if self.db.state.get().paused:
            return None
        if not self.db.files.count(FileState.WAITING):
            return None
        if self.inventory.quiet_for() < self.cfg.quiet_seconds or self.inventory.busy():
            return None
        try:
            script = self.lifecycle.resolve()
        except scripts.ScriptError as exc:
            self.alerts.raise_("script", "no processor", str(exc))
            return None
        self.alerts.clear("script")
        job = self.lifecycle.dispatch(script)
        if job is not None:
            self.lifecycle.advance(job)
            job = self.db.jobs.get(job.id)
        return job

    def update_status(self, job) -> None:
        paused = self.db.state.get().paused
        waiting = self.db.files.count(FileState.WAITING)
        if job is not None and job.state not in JobState.FINISHED:
            status, detail = Status.RUNNING, f"{job.name}: {job.state}" + (
                f", {job.progress}" if job.progress else "")
        elif paused:
            status, detail = Status.PAUSED, (f"{waiting} files waiting" if waiting else None)
        elif waiting:
            try:
                self.lifecycle.resolve()
                status, detail = Status.SETTLING, f"{waiting} files waiting for a quiet folder"
            except scripts.ScriptError as exc:
                status, detail = Status.NO_SCRIPT, str(exc)
        else:
            status, detail = Status.IDLE, None
        self.db.state.set_status(status, detail)

    # -- the lock, the folders, recovery ----------------------------------------------------------

    def prepare(self) -> bool:
        """Make the hopper's folders, take the workspace's lock, put the code in place,
        pick up unfinished jobs."""
        cfg = self.cfg
        problem = self.make_folders()
        if problem:
            self.db.state.set_status(Status.UNAVAILABLE, problem)
            self.alerts.raise_("unavailable", "folder unavailable", problem)
            self.resting_until = self.clock() + cfg.scan_seconds
            return False
        holder = self.lock()
        if holder:
            self.db.state.set_status(Status.LOCKED, holder)
            self.alerts.raise_("locked", "locked", holder)
            self.resting_until = self.clock() + cfg.scan_seconds
            return False
        self.alerts.clear("unavailable")
        self.alerts.clear("locked")
        problem = self.setup()
        if problem:
            self.db.state.set_status(Status.NO_SCRIPT, problem)
            self.alerts.raise_("setup", "can't put the code in place", problem)
            self.resting_until = self.clock() + cfg.scan_seconds
            return False
        self.alerts.clear("setup")
        self.lifecycle.recover()
        self.ready = True
        return True

    def make_folders(self) -> Optional[str]:
        cfg = self.cfg
        if not cfg.input_dir.is_dir() and not cfg.input_dir.parent.is_dir():
            return (f"{cfg.input_dir} doesn't exist, nor does {cfg.input_dir.parent} (is the "
                    "share mounted at the same path?)")
        # The input too: a hopper fed by another may start first. Only ever inside a folder
        # that exists, so a share that isn't mounted is never made in the container.
        for name, path in (("input", cfg.input_dir), ("output", cfg.output_dir),
                           ("unprocessed", cfg.unprocessed_dir), ("workspace", cfg.workspace_dir)):
            if path.is_dir():
                continue
            # The workspace may be two levels down (.hopper/movies): its parent is hopper's own.
            parent = path.parent
            if name == "workspace" and not parent.is_dir() and parent.parent.is_dir():
                try:
                    parent.mkdir()
                except OSError as exc:
                    return f"can't make {parent}: {exc.strerror}"
            if not parent.is_dir():
                return f"the {name} folder {path}: {parent} doesn't exist"
            try:
                path.mkdir()
            except OSError as exc:
                return f"can't make the {name} folder {path}: {exc.strerror}"
            self.db.history.add("made a folder", None, f"the {name} folder {path}")
        if not fsops.same_mount(cfg.workspace_dir, cfg.output_dir, cfg.unprocessed_dir):
            return ("the workspace, output and unprocessed folders aren't inside one mount, so "
                    "files can't be moved between them: mount the share once, whole")
        return None

    def lock(self) -> Optional[str]:
        """Take the workspace's lock. None if we have it, else who has it."""
        if self.lock_fd is not None:
            return None
        path = self.cfg.workspace_dir / LOCK
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                holder = os.pread(fd, 200, 0).decode(errors="replace").strip()
            finally:
                os.close(fd)
            return f"{self.cfg.workspace_dir} is in use by another hopper ({holder or 'unknown'})"
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{self.cfg.name} pid {os.getpid()} on {os.uname().nodename}\n".encode(), 0)
        self.lock_fd = fd
        return None

    def beat(self) -> None:
        """The heartbeat from inside a long part of the hopper's turn (comparing big
        files while publishing a job), which the loop only comes back round to when that
        part is done. Without it the web UI and `hopper health` call a hopper that's busy
        for more than two minutes down. As often as the loop's (HEARTBEAT_SECONDS), and
        guarded: it never stops the work it beats for."""
        self.guard(self.heartbeat)

    def heartbeat(self) -> None:
        now = self.clock()
        if now - self.last_heartbeat < HEARTBEAT_SECONDS:
            return
        self.last_heartbeat = now
        path = self.cfg.heartbeat
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"at": now, "pid": os.getpid(), "version": __version__,
                                   "name": self.cfg.name, "id": self.id}) + "\n")
        os.replace(tmp, path)
        if now - self.last_tidy > 3600:
            self.last_tidy = now
            inbox.tidy(self.cfg.requests_dir)      # by the files' own times
