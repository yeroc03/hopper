"""Runner: runs one script as a child process and watches it, without waiting on it.

The manager starts a script with ``Child.start`` and calls ``poll`` on every
loop pass, so the loop (requests, scans, the heartbeat) keeps going meanwhile. Everything the script
prints, including the output of any tool containers it runs in the
foreground, goes to its log file as it happens.

A script runs in its own process group, so stopping it also stops whatever
it started inside the hopper container. Tool containers it started through
Docker run beside hopper, not inside it: ``docker.remove_labelled`` takes
care of those.
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

GRACE_SECONDS = 10


class Child:
    def __init__(self, argv: List[str], cwd: Path, env: Dict[str, str], log_path: Path,
                 timeout_seconds: int = 0, clock: Callable[[], float] = time.time):
        self.argv = argv
        self.cwd = cwd
        self.env = env
        self.log_path = log_path
        self.timeout_seconds = timeout_seconds
        self.clock = clock
        self.proc: Optional[subprocess.Popen] = None
        self.started = 0.0
        self.timed_out = False
        self.stopped = False

    def start(self, header: str = "") -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "ab") as log:
            if header:
                log.write(header.encode() + b"\n")
                log.flush()
            self.proc = subprocess.Popen(
                self.argv, cwd=self.cwd, env=self.env, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.started = self.clock()

    @property
    def elapsed(self) -> float:
        return self.clock() - self.started

    def poll(self) -> Optional[int]:
        """The exit code once the script has finished; None while it runs.

        A script past its timeout is stopped, and then counts as finished with
        its signal's exit code; timed_out says why.
        """
        if self.proc is None:
            raise RuntimeError("not started")
        code = self.proc.poll()
        if code is not None:
            return code
        if self.timeout_seconds and self.elapsed > self.timeout_seconds:
            self.timed_out = True
            return self.stop()
        return None

    def stop(self) -> int:
        """Stop the script and everything it started in its process group."""
        self.stopped = True
        assert self.proc is not None
        for sig, wait in ((signal.SIGTERM, GRACE_SECONDS), (signal.SIGKILL, 5)):
            try:
                os.killpg(self.proc.pid, sig)
            except ProcessLookupError:
                break
            try:
                return self.proc.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                continue
        return self.proc.wait()

    def log(self, line: str) -> None:
        with open(self.log_path, "a") as log:
            log.write(line + "\n")


def last_line(log_path: Path, max_bytes: int = 4096) -> str:
    """The last non-empty line of a log: usually the script's own last words."""
    try:
        with open(log_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("== ")]
    return lines[-1][:300] if lines else ""
