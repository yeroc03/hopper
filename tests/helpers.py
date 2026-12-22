"""Test helpers: a throwaway share, scripts, and a manager driven by a fake clock.

``Env`` builds, in a temporary folder::

    share/_download            the input folder (Syncthing's, in real life)
    share/processed            the output folder
    share/_unprocessed         the unprocessed folder
    share/.hopper/<name>       the workspace
    processor/                 "your" processor, a folder source: its process (and helpers)
    steps/                     "your" postprocess steps, folder sources: steps/NAME/postprocess
    data/                      hopper's database, logs, requests, its code put in place

HOPPER_PROCESS is the processor folder unless a test names another. The
library is the repository's own library/ folder, so hopper's own processor
and steps are what the tests run.

The clock is fake: ``advance(seconds)`` moves it, and nothing waits for real
time except the scripts themselves (real processes). ``run_until`` ticks the
manager, giving scripts a moment of real time between ticks.

Set TEST_ROOT to a folder on btrfs to run the tests with real reflinks.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
# The CLI tests run hopper's command in this process: it mustn't become PUID.
os.environ.pop("PUID", None)
os.environ.pop("PGID", None)

from hopper import config  # noqa: E402
from hopper.alerts import Alerts  # noqa: E402
from hopper.manager import Manager  # noqa: E402
from hopper.model import JobState  # noqa: E402

LIBRARY = REPO / "library"
MOVE = LIBRARY / "processors" / "move" / "process"
TEMPLATE = REPO / "template"
FAKE_BIN = HERE / "bin"

# hopper logs warnings and errors as it works; tests provoke plenty on purpose.
if not os.environ.get("HOPPER_TEST_LOG"):
    logging.getLogger("hopper").addHandler(logging.NullHandler())
    logging.getLogger("hopper").propagate = False


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def temp_root() -> Path:
    base = os.environ.get("TEST_ROOT")
    return Path(tempfile.mkdtemp(prefix="hopper-test-", dir=base or None))


class Env:
    def __init__(self, test=None, name: str = "movies", process: Optional[str] = None,
                 postprocess: Optional[str] = "none", extra_env: Optional[Dict[str, str]] = None,
                 **settings):
        self.root = temp_root()
        if test is not None:
            test.addCleanup(self.close)
        self.name = name
        self.share = self.root / "share"
        self.watch = self.share / "_download"
        self.processed = self.share / "processed"
        self.unprocessed = self.share / "_unprocessed"
        self.scratch = self.share / ".hopper" / name
        self.processor = self.root / "processor"
        self.steps = self.root / "steps"
        self.data = self.root / "data"
        for d in (self.watch, self.processor, self.steps):
            d.mkdir(parents=True)
        self.clock = FakeClock()
        self.sent: List[tuple] = []
        self.docker_log = self.root / "docker.log"
        self.env = {
            "HOPPER_NAME": name, "HOPPER_INPUT": str(self.watch),
            "HOPPER_DATA_DIR": str(self.data), "HOPPER_PROCESS": str(self.processor),
            "HOPPER_LIBRARY_DIR": str(LIBRARY), "HOPPER_QUIET_SECONDS": "60",
            "HOPPER_SCAN_SECONDS": "10",
            "PATH": f"{FAKE_BIN}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "DOCKER_LOG": str(self.docker_log),
            "PYTHONPATH": str(REPO),        # a job runs its own copy of move: in the image hopper is installed
        }
        if process:
            self.env["HOPPER_PROCESS"] = process
        if postprocess is not None:
            self.env["HOPPER_POSTPROCESS"] = postprocess
        for key, value in settings.items():
            self.env["HOPPER_" + key.upper()] = str(value)
        self.env.update(extra_env or {})
        self.manager: Optional[Manager] = None
        # hopper itself runs `docker` too (to remove a job's containers): the stand-in
        if str(FAKE_BIN) not in os.environ.get("PATH", ""):
            os.environ["PATH"] = f"{FAKE_BIN}:{os.environ.get('PATH', '')}"
        os.environ["DOCKER_LOG"] = str(self.docker_log)

    # -- set-up ---------------------------------------------------------------------------------

    def config(self) -> config.Config:
        return config.load(self.env)

    def start(self) -> Manager:
        cfg = self.config()
        alerts = Alerts(cfg.name, {}, send=self._send)
        self.manager = Manager(cfg, clock=self.clock, env=self.env, alerts=alerts)
        alerts.history = self.manager._alert_history
        self.manager.start()
        return self.manager

    def _send(self, title: str, message: str, kind: str) -> bool:
        self.sent.append((title, message))
        return True

    def close(self) -> None:
        if self.manager is not None:
            try:
                self.manager.shutdown()
            except Exception:
                pass                  # its folders may be gone already (another cleanup's)
            finally:
                self.manager.db.close()
            self.manager = None
        shutil.rmtree(self.root, ignore_errors=True)

    @property
    def db(self):
        return self.manager.db

    def script(self, kind: str, name: str, body: str, shebang: str = "#!/bin/bash") -> Path:
        """A script of "yours". kind "process": the processor's entry point, process (name
        is only a label); "file": a script run once per file, which the processor's process
        hands each file to through the template's each_file (the template's _hopper.sh and
        _each.py are copied in); "postprocess": a step, the folder steps/NAME with its
        entry point, postprocess, in it, named in HOPPER_POSTPROCESS by the folder's path
        (env.postprocess)."""
        if kind == "process":
            path = self.processor / "process"
        elif kind == "file":
            path = self.processor / name
            for helper in ("_hopper.sh", "_each.py"):
                shutil.copy(TEMPLATE / helper, self.processor / helper)
            (self.processor / "process").write_text(
                "#!/bin/bash\nset -euo pipefail\n"
                'here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)\n'
                'source "$here/_hopper.sh" "$1" "$2"\nshift 2\n'
                f'each_file "$here/{name}" "$@"\n')
        else:
            path = self.steps / name / "postprocess"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{shebang}\n{body.strip()}\n")
        path.chmod(0o755)
        return path

    def postprocess(self, text: str) -> None:
        """HOPPER_POSTPROCESS, with each @NAME a step of yours (steps/NAME)."""
        self.env["HOPPER_POSTPROCESS"] = " ".join(
            str(self.steps / word[1:]) if word.startswith("@") else word for word in text.split(" "))

    def drop(self, rel: str, content: str = "x", mtime: Optional[float] = None) -> Path:
        """A file arriving the way Syncthing delivers one: written aside, then renamed in."""
        path = self.watch / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".syncthing.{path.name}.tmp")
        tmp.write_text(content)
        if mtime is not None:
            os.utime(tmp, (mtime, mtime))
        os.replace(tmp, path)
        return path

    # -- driving the manager ---------------------------------------------------------------------

    def tick(self) -> None:
        self.manager.tick()

    def advance(self, seconds: float) -> None:
        self.clock.advance(seconds)

    def settle(self) -> None:
        """Let the folder go quiet: a scan sees what arrived, quiet_seconds pass, a job starts."""
        scan = self.manager.cfg.scan_seconds
        self.advance(scan)
        self.tick()
        self.advance(self.manager.cfg.quiet_seconds + scan + 1)
        self.tick()

    def run_until(self, done: Callable[[], bool], timeout: float = 15.0, step: float = 1.0) -> None:
        deadline = time.monotonic() + timeout
        while not done():
            if time.monotonic() > deadline:
                raise AssertionError("timed out waiting; history:\n" + self.history_text())
            self.tick()
            if done():
                return
            time.sleep(0.02)
            self.advance(step)

    def idle(self) -> bool:
        if self.db.jobs.active():
            return False
        return not any(j.state == JobState.QUEUED for j in self.db.jobs.recent(limit=20))

    def finish(self, timeout: float = 15.0) -> None:
        self.run_until(self.idle, timeout)

    def process(self, timeout: float = 15.0):
        """Settle, run the job that starts, and return it, finished."""
        self.settle()
        self.finish(timeout)
        return self.db.jobs.recent(kind="job", limit=1)[0]

    # -- looking ---------------------------------------------------------------------------------

    def files(self, folder: Path) -> Dict[str, str]:
        """Every file under folder, relative path -> content."""
        if not folder.is_dir():
            return {}
        return {p.relative_to(folder).as_posix(): p.read_text(errors="replace")
                for p in sorted(folder.rglob("*")) if p.is_file()}

    def outcomes(self, job) -> Dict[str, tuple]:
        return {f.path: (f.outcome, f.current_path) for f in self.db.passes.taken(job.id)}

    def history_text(self) -> str:
        if not self.manager:
            return ""
        return "\n".join(f"  {e.at} {e.job or ''} {e.event}: {e.detail or ''}"
                         for e in reversed(self.db.history.recent(limit=60)))

    def log(self, job) -> str:
        path = self.data / "logs" / f"{job.name}.log"
        return path.read_text() if path.exists() else ""
