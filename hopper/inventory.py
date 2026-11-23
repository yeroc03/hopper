"""Inventory: a pipeline's watch folder compared with what the database remembers.

Each scan walks the watch folder and settles every difference:

- a path not seen before, or a known path with a new inode: a new file
  (a re-download or a repack gets a new inode, because Syncthing and most
  copy tools write to a temporary name and rename it into place);
- a known file whose size or modification time changed: the same file,
  still being written; the folder isn't quiet yet;
- a remembered file that's no longer there: gone.

It also keeps an eye on temp files (``.syncthing.*.tmp``, ``*.part``...):
while one is still growing, the folder isn't quiet. One that hasn't changed
for ``stalled_minutes`` is a stalled download and stops counting.

The very first scan of a pipeline records what's already there as handled,
so a new hopper doesn't process an existing pile until you ask
(``hopper reset <pipeline> null``), unless the pipeline says
``first_scan = "null"``: then everything already there is new.

A scan that couldn't read part of the folder never concludes that files there
are gone.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Tuple

from . import fsops
from .config import Pipeline, Settings
from .db import Database
from .model import FileState


@dataclass
class Watch:
    """What the inventory remembers about one watch folder between scans (in memory)."""
    last_change: float = 0.0                       # the clock, when anything last changed
    temps: Dict[str, Tuple[int, int, float]] = field(default_factory=dict)  # path -> size, mtime, since
    errors: List[str] = field(default_factory=list)


@dataclass
class ScanResult:
    arrived: int = 0
    gone: int = 0
    growing: bool = False          # a file or temp file is still being written
    first: bool = False
    errors: List[str] = field(default_factory=list)


class Inventory:
    def __init__(self, db: Database, settings: Settings, clock: Callable[[], float]):
        self.db = db
        self.settings = settings
        self.clock = clock
        self.watches: Dict[str, Watch] = {}

    def watch(self, name: str) -> Watch:
        return self.watches.setdefault(name, Watch(last_change=self.clock()))

    def scan(self, p: Pipeline, as_handled: bool = False) -> ScanResult:
        """Walk the watch folder and record what changed. as_handled: new files count as seen."""
        w = self.watch(p.name)
        now = self.clock()
        result = ScanResult()
        errors: List[str] = []
        if not p.watch_dir.is_dir():
            result.errors = [f"{p.watch_dir} isn't a folder (or can't be read)"]
            w.errors = result.errors
            return result
        files, temps = fsops.walk(p.watch_dir, self.settings.temp_patterns, errors)
        result.errors = errors
        w.errors = errors

        row = self.db.pipelines.ensure(p.name)
        result.first = not row.seeded
        seen_already = as_handled or (result.first and p.first_scan == "now")
        new_state = FileState.HANDLED if seen_already else FileState.WAITING
        known = self.db.files.known(p.name)
        changed = False
        arrivals: Dict[str, List[str]] = {}       # top-level entry -> files, for the history

        with self.db.transaction():
            for rel, e in files.items():
                k = known.get(rel)
                if k is None or k.inode != e.inode:
                    self.db.files.arrived(p.name, rel, e.inode, e.size, e.mtime_ns, new_state)
                    changed = True
                    result.arrived += 1
                    if new_state == FileState.WAITING:
                        arrivals.setdefault(fsops.top_name(rel), []).append(
                            rel + (" (again)" if k else ""))
                elif (k.size, k.mtime_ns) != (e.size, e.mtime_ns):
                    self.db.files.changed(k.id, e.size, e.mtime_ns)
                    changed = True
                    if k.state == FileState.WAITING:
                        result.growing = True
            if not errors:
                for rel, k in known.items():
                    if rel not in files:
                        self.db.files.gone(k.id)
                        changed = True
                        result.gone += 1
                        if k.state == FileState.WAITING:
                            self.db.history.add("gone before it was processed", p.name, detail=rel)
            for top, names in arrivals.items():
                self.db.history.add("arrived", p.name, detail=names[0] if len(names) == 1
                                    else f"{top}/ ({len(names)} files)")
            if result.first:
                self.db.pipelines.set_seeded(p.name)
                if p.first_scan == "now":
                    detail = (f"{len(files)} files already here recorded as seen; "
                              f"`hopper reset {p.name} null` would process them")
                else:
                    detail = f"{len(files)} files already here are new (first_scan = null)"
                self.db.history.add("first scan", p.name, detail=detail)

        # Temp files: growing ones hold the folder; stalled ones stop counting.
        stalled_after = self.settings.stalled_minutes * 60
        seen = {}
        for rel, e in temps.items():
            before = w.temps.get(rel)
            since = before[2] if before and before[:2] == (e.size, e.mtime_ns) else now
            seen[rel] = (e.size, e.mtime_ns, since)
            if now - since < stalled_after:
                result.growing = True
        w.temps = seen

        if changed or result.growing:
            w.last_change = now
        return result

    def quiet_for(self, name: str) -> float:
        """Seconds since anything changed in the watch folder."""
        return self.clock() - self.watch(name).last_change

    def busy(self, name: str) -> bool:
        """A temp file is still growing (or hasn't stalled yet)."""
        w = self.watch(name)
        stalled_after = self.settings.stalled_minutes * 60
        return any(self.clock() - since < stalled_after for _s, _m, since in w.temps.values())


def batch(waiting, max_files: int):
    """The files for the next job: whole top-level entries, oldest first, up to max_files.

    A release folder is never split across two jobs. One that alone holds
    more than max_files still goes, whole, as a job of its own.
    """
    groups: Dict[str, list] = {}
    order: List[str] = []
    for f in waiting:
        top = fsops.top_name(f.path)
        if top not in groups:
            groups[top] = []
            order.append(top)
        groups[top].append(f)
    chosen: list = []
    for top in order:
        group = groups[top]
        if chosen and len(chosen) + len(group) > max_files:
            break
        chosen.extend(group)
        if len(chosen) >= max_files:
            break
    return chosen
