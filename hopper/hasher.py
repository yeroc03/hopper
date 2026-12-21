"""Hasher: greedy's work, hashing files in the time the hopper spends waiting.

With ``HOPPER_HASH=greedy`` every file is hashed as it arrives. That's a full read
of each, so it's done a slice at a time (``SLICE``) at the end of the manager's
turn, which is only reached when there's nothing better to do: the folder is
settling, the processor is running, nothing is happening. Requests and the
heartbeat go on in between, and no job waits.

What it hashes, one file at a time:

1. **arrivals**, once they've been still for one scan: the ones waiting, and the ones
   a job has just taken;
2. **placed files** whose arrival wasn't hashed in time (a quiet two minutes isn't
   enough for 50 GB): the file in the output folder, which is what the next
   duplicate will be compared with. Only what jobs placed since the hopper was set
   to greedy: it never sets off through a whole library.

A file being hashed is only in memory: a restart starts it over. One that
changes meanwhile is thrown away; the next scan sees it as it is then.
Files small enough for their fingerprint to be their hash (``content``) are
hashed when a job takes them.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Set

from . import content, jobs
from .config import Config
from .db import Database
from .model import FileRow, Pass
from .spec.settings import GREEDY

SLICE = 256 << 20           # read at most this much in one turn ...
SECONDS = 1.0               # ... for at most this long
LOOKS = 100                 # how many files to look at in a turn, for one that needs reading


@dataclass
class Work:
    """The file being read: an arrival, or one a job placed."""
    reading: content.Reading
    arrival: Optional[FileRow] = None
    placed: Optional[Pass] = None


class Hasher:
    def __init__(self, db: Database, cfg: Config, clock: Callable[[], float],
                 beat: Optional[Callable[[], None]] = None):
        self.db = db
        self.cfg = cfg
        self.clock = clock
        self.beat = beat
        self.work: Optional[Work] = None
        self.unreadable: Set[int] = set()       # arrivals that can't be read, until a restart
        self.after = 0                          # the last placed file looked at

    def step(self) -> None:
        """Spend a moment on it."""
        if self.cfg.hash != GREEDY:
            return
        if self.work is None:
            self.work = self._next_arrival() or self._next_placed()
        if self.work is None or not self.work.reading.step(SLICE, SECONDS, self.beat):
            return
        work, self.work = self.work, None
        sha256 = work.reading.digest()
        if sha256 is None:
            return                              # it changed while it was read
        if work.arrival is not None:
            self.db.files.hashed(work.arrival.id, sha256)
        else:
            path = work.reading.path
            self._placed(work.placed, path, sha256)
            if jobs.same_identity(jobs.identity(path), work.placed.copy):
                content.mark(path, sha256, was=work.reading.was)

    def close(self) -> None:
        if self.work is not None:
            self.work.reading.close()
            self.work = None

    # -- arrivals --------------------------------------------------------------------------------

    def _next_arrival(self) -> Optional[Work]:
        still = self.clock() - self.cfg.scan_seconds
        for row in self.db.files.unhashed(2 * content.ENDS, still, LOOKS):
            path = self.cfg.input_dir / row.path
            if row.id in self.unreadable:
                continue
            try:
                st = path.stat()
                if (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) != \
                        (row.inode, row.size, row.mtime_ns, row.ctime_ns):
                    continue                    # it has changed: the next scan will say how
                known = content.known(path)     # from the hopper before
                if known:
                    self.db.files.hashed(row.id, known)
                    continue
                return Work(content.Reading(path), arrival=row)
            except FileNotFoundError:
                continue
            except OSError:
                self.unreadable.add(row.id)
        return None

    # -- what jobs placed ------------------------------------------------------------------------

    def _next_placed(self) -> Optional[Work]:
        found = self.db.passes.placed_unhashed(self.after, LOOKS)
        if not found and self.db.jobs.active() is None:
            self.after = self.db.passes.last()          # nothing up to here: don't look again
        for p in found:
            self.after = p.id
            path = self._where(p)
            if not jobs.same_identity(jobs.identity(path), p.copy):
                continue                        # somebody has moved it, or put another there
            known = content.known(path)
            if known is None and p.original_sha256 and content.unchanged(path, p.size, p.mtime_ns, p.fingerprint):
                known = p.original_sha256       # the arrival was hashed in time, after all
                content.mark(path, known, p.fingerprint, (p.size, p.mtime_ns))
            if known:
                self._placed(p, path, known)
                continue
            try:
                return Work(content.Reading(path), placed=p)
            except OSError:
                continue
        return None

    def _placed(self, p: Pass, path: Path, sha256: str) -> None:
        self.db.passes.hashed(p.id, sha256)
        if p.original_sha256 is None and not p.made and content.unchanged(path, p.size, p.mtime_ns, p.fingerprint):
            self.db.files.hashed(p.file_id, sha256)         # the processor left it as it was

    def _where(self, p: Pass) -> Path:
        return self.cfg.as_of(self.db.jobs.get(p.job_id).hopper).output_dir / (p.current_path or "")
