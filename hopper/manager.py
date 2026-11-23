"""Manager: the long-running loop at the heart of a hopper container.

Once a second it:

1. carries out requests from the inbox (``controls``);
2. for each pipeline: scans the watch folder every ``scan_seconds``
   (``inventory``), moves its job on (``lifecycle``), or, when files are
   waiting and the folder has been quiet for ``quiet_seconds``, starts the
   next job;
3. writes a heartbeat, so ``hopper health`` and the web UI can tell it's alive.

The rules it keeps:

- One job at a time per pipeline. Pipelines don't wait for each other.
- Nothing escapes the loop. Each pipeline's turn is guarded: an error is
  logged, alerted once, shown as the pipeline's status, and that pipeline
  rests for ``scan_seconds`` before trying again. Under Docker's restart
  policy an exception that ended the loop would become a crash loop.
- Each pipeline's scratch folder is locked while the manager runs, so two
  hoppers pointed at the same folders can't trip over each other: the
  second one says "locked" and waits.
- It never creates a share: a pipeline's folders are created only inside a
  folder that already exists, so a share that isn't mounted shows as
  "unavailable" instead of quietly filling the container's own disk.
- A pipeline whose scratch, processed and unprocessed folders aren't in one
  mount is "unavailable" too: every job would stop at publishing, because
  files can't be renamed from one mount to another.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import signal
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Dict, Optional

from . import __version__, fsops, inbox, scripts
from .alerts import Alerts
from .config import Config, Pipeline
from .controls import Controls
from .db import Database
from .inventory import Inventory
from .lifecycle import Lifecycle
from .model import KIND_DRY, JobState

log = logging.getLogger("hopper")

TICK_SECONDS = 1.0
HEARTBEAT_SECONDS = 10.0


class Status:
    """What a pipeline is doing, in a word (the pipelines table's status column)."""
    IDLE = "idle"                    # nothing waiting
    SETTLING = "settling"            # files waiting for the folder to be quiet
    RUNNING = "running"              # a job is under way
    PAUSED = "paused"
    NO_SCRIPT = "no script"          # files waiting, but no process script to run
    LOCKED = "locked"                # another hopper holds this pipeline's scratch folder
    UNAVAILABLE = "unavailable"      # a folder is missing or can't be read
    ERROR = "error"                  # something went wrong in hopper itself: see the log


class Manager:
    def __init__(self, config: Config, clock: Callable[[], float] = time.time,
                 env: Optional[Dict[str, str]] = None, alerts: Optional[Alerts] = None):
        self.config = config
        self.settings = config.settings
        self.clock = clock
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.settings.database, clock=clock)
        self.alerts = alerts or Alerts(self.settings.instance, env, history=self._alert_history)
        self.inventory = Inventory(self.db, self.settings, clock)
        self.lifecycle = Lifecycle(config, self.db, self.alerts, clock, env)
        self.controls = Controls(config, self.db, self.inventory, self.lifecycle)
        self.locks: Dict[Path, int] = {}
        self.ready: Dict[str, bool] = {}           # pipeline -> locked and recovered
        self.next_scan: Dict[str, float] = {}
        self.resting: Dict[str, float] = {}        # pipeline -> until when, after an error
        self.last_heartbeat = 0.0
        self.last_tidy = 0.0
        self.stopping = False

    def _alert_history(self, title: str, message: str) -> None:
        self.db.history.add("alert", None, None, f"{title}: {message}")

    # -- the loop -----------------------------------------------------------------------------

    def start(self) -> None:
        """Record who we are, for status and the web UI."""
        snapshot = {
            "version": __version__,
            "settings": _jsonable(asdict(self.settings)),
            "pipelines": [_jsonable(asdict(p)) for p in self.config.pipelines],
        }
        self.db.kv.set("config", json.dumps(snapshot, sort_keys=True))
        self.db.kv.set("started_at", self.db.now())
        self.db.kv.set("version", __version__)
        for p in self.config.pipelines:
            self.db.pipelines.ensure(p.name)
        self.db.history.add("started", None, None,
                            f"hopper {__version__}, pipelines: {', '.join(self.config.names)}")
        log.info("hopper %s (%s) started: %s", __version__, self.settings.instance,
                 ", ".join(f"{p.name} watching {p.watch_dir}" for p in self.config.pipelines))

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
        self.guard(None, self.controls.handle_all)
        for p in self.config.pipelines:
            if self.clock() < self.resting.get(p.name, 0):
                continue
            self.guard(p, self.turn, p)
        self.guard(None, self.heartbeat)

    def guard(self, p: Optional[Pipeline], fn, *args) -> None:
        try:
            fn(*args)
            if p is not None:
                self.alerts.clear(f"error:{p.name}")
        except Exception as exc:                       # the loop must go on
            where = p.name if p else "hopper"
            log.exception("%s: %s", where, exc)
            self.alerts.raise_(f"error:{where}", f"{where}: error", f"{type(exc).__name__}: {exc}")
            if p is not None:
                self.db.pipelines.set_status(p.name, Status.ERROR, f"{type(exc).__name__}: {exc}")
                self.resting[p.name] = self.clock() + self.settings.scan_seconds

    def shutdown(self) -> None:
        self.lifecycle.shutdown()
        for fd in self.locks.values():
            os.close(fd)
        self.locks.clear()
        self.db.history.add("stopped", None, None, None)
        self.db.close()

    # -- one pipeline's turn ------------------------------------------------------------------

    def turn(self, p: Pipeline) -> None:
        if not self.ready.get(p.name):
            if not self.prepare(p):
                return
        now = self.clock()
        if now >= self.next_scan.get(p.name, 0):
            self.next_scan[p.name] = now + self.settings.scan_seconds
            result = self.inventory.scan(p)
            if result.errors:
                self.db.pipelines.set_status(p.name, Status.UNAVAILABLE, result.errors[0])
                self.alerts.raise_(f"unavailable:{p.name}", f"{p.name}: can't read the watch folder",
                                   "; ".join(result.errors[:3]))
                if not p.watch_dir.is_dir():
                    return
            else:
                self.alerts.clear(f"unavailable:{p.name}")

        job = self.db.jobs.active(p.name)
        if job:
            self.lifecycle.advance(job, p)
            job = self.db.jobs.get(job.id)
        if job is None or job.state in JobState.FINISHED:
            job = self.next_job(p)
        self.update_status(p, job)

    def next_job(self, p: Pipeline):
        """Start the next job, if one is due: a queued dry run first, then real work."""
        for queued in reversed(self.db.jobs.recent(kind=KIND_DRY, pipeline=p.name, limit=50)):
            if queued.state == JobState.QUEUED:
                self.lifecycle.advance(queued, p)
                return self.db.jobs.get(queued.id)
        row = self.db.pipelines.get(p.name)
        if row and row.paused:
            return None
        if not self.db.files.count(p.name, "waiting"):
            return None
        if self.inventory.quiet_for(p.name) < p.quiet_seconds or self.inventory.busy(p.name):
            return None
        try:
            script = self.lifecycle.resolve(p, None)
        except scripts.ScriptError as exc:
            self.alerts.raise_(f"script:{p.name}", f"{p.name}: no process script", str(exc))
            return None
        self.alerts.clear(f"script:{p.name}")
        job = self.lifecycle.dispatch(p, script)
        if job is not None:
            self.lifecycle.advance(job, p)
            job = self.db.jobs.get(job.id)
        return job

    def update_status(self, p: Pipeline, job) -> None:
        row = self.db.pipelines.get(p.name)
        waiting = self.db.files.count(p.name, "waiting")
        if job is not None and job.state not in JobState.FINISHED:
            status, detail = Status.RUNNING, f"{job.name}: {job.state}" + (
                f", {job.progress}" if job.progress else "")
        elif row and row.paused:
            status, detail = Status.PAUSED, (f"{waiting} files waiting" if waiting else None)
        elif waiting:
            try:
                self.lifecycle.resolve(p, None)
                status, detail = Status.SETTLING, f"{waiting} files waiting for a quiet folder"
            except scripts.ScriptError as exc:
                status, detail = Status.NO_SCRIPT, str(exc)
        else:
            status, detail = Status.IDLE, None
        self.db.pipelines.set_status(p.name, status, detail)

    # -- locks, folders, recovery ---------------------------------------------------------------

    def prepare(self, p: Pipeline) -> bool:
        """Make the pipeline's folders, take its lock, pick up its unfinished jobs."""
        problem = self.make_folders(p)
        if problem:
            self.db.pipelines.set_status(p.name, Status.UNAVAILABLE, problem)
            self.alerts.raise_(f"unavailable:{p.name}", f"{p.name}: folder unavailable", problem)
            self.resting[p.name] = self.clock() + self.settings.scan_seconds
            return False
        holder = self.lock(p.scratch_dir)
        if holder:
            self.db.pipelines.set_status(p.name, Status.LOCKED, holder)
            self.alerts.raise_(f"locked:{p.name}", f"{p.name}: locked", holder)
            self.resting[p.name] = self.clock() + self.settings.scan_seconds
            return False
        self.alerts.clear(f"unavailable:{p.name}")
        self.alerts.clear(f"locked:{p.name}")
        self.lifecycle.recover(p)
        self.ready[p.name] = True
        return True

    def make_folders(self, p: Pipeline) -> Optional[str]:
        if not p.watch_dir.is_dir():
            return f"{p.watch_dir} doesn't exist (is the share mounted at the same path?)"
        for name, path in (("scratch_dir", p.scratch_dir), ("processed_dir", p.processed_dir),
                           ("unprocessed_dir", p.unprocessed_dir)):
            if path.is_dir():
                continue
            if not path.parent.is_dir():
                return f"{name} {path}: {path.parent} doesn't exist"
            try:
                path.mkdir()
            except OSError as exc:
                return f"can't make {name} {path}: {exc.strerror}"
        if not fsops.same_mount(p.scratch_dir, p.processed_dir, p.unprocessed_dir):
            return ("scratch_dir, processed_dir and unprocessed_dir aren't inside one mount, so "
                    "files can't be moved between them: mount the share once, whole")
        return None

    def lock(self, scratch_dir: Path) -> Optional[str]:
        """Take the scratch folder's lock. None if we have it, else who has it."""
        if scratch_dir in self.locks:
            return None
        path = scratch_dir / "lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                holder = os.pread(fd, 200, 0).decode(errors="replace").strip()
            finally:
                os.close(fd)
            return f"{scratch_dir} is in use by another hopper ({holder or 'unknown'})"
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{self.settings.instance} pid {os.getpid()} on {os.uname().nodename}\n"
                  .encode(), 0)
        self.locks[scratch_dir] = fd
        return None

    def heartbeat(self) -> None:
        now = self.clock()
        if now - self.last_heartbeat < HEARTBEAT_SECONDS:
            return
        self.last_heartbeat = now
        path = self.settings.heartbeat
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"at": now, "pid": os.getpid(), "version": __version__,
                                   "instance": self.settings.instance}) + "\n")
        os.replace(tmp, path)
        if now - self.last_tidy > 3600:
            self.last_tidy = now
            inbox.tidy(self.settings.requests_dir)      # by the files' own times


def _jsonable(data):
    if isinstance(data, dict):
        return {k: _jsonable(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [_jsonable(v) for v in data]
    if isinstance(data, Path):
        return str(data)
    return data
