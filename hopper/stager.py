"""Stager: fills a new job folder with copies of the job's files.

For a real job the files come from the input folder; for a dry run, from
whatever folder the dry run reads. Either way the originals are only read.

Before copying a file the stager checks it's still the file the job was
given: the same one, no bigger, no newer. One that changed or left since the
last scan is taken out of the job and left to the next scan.

This is also when a file is settled: it has stopped changing, so its
fingerprint is taken, and its sha256 too if that costs nothing (``content``):
it's a small file, it carries one from the hopper before, or it has to be
copied in full, so all of it is read anyway. The copy carries the hash from
here on.

After an interruption (the container restarted mid-job) ``restage`` builds
the folder again: fresh copies of originals still in place, and the job's
own untouched copies of any that have since left the input folder, so
nothing that existed only in the job folder is lost.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import content, fsops, jobs
from .config import Config
from .db import Database
from .model import FileState, Job, Outcome, Pass
from .scripts import Script
from .spec.settings import NO_HASH


@dataclass
class Settled:
    """What's found out about a file as it's staged."""
    taken: Pass
    copy: jobs.Ident
    generation: Optional[int]           # the original's
    fingerprint: Optional[str]
    sha256: Optional[str]


class Stager:
    def __init__(self, db: Database, cfg: Config,
                 alert: Optional[Callable[[str, str, str], None]] = None,
                 beat: Optional[Callable[[], None]] = None):
        self.db = db
        self.cfg = cfg
        self.alert = alert or (lambda key, title, message: None)
        self.beat = beat            # the manager's heartbeat, kept going while copying

    def folder_for(self, job: Job) -> jobs.Folder:
        """A new job folder in the workspace. A folder left over under the same name (from
        a database that was reset, say) is left alone, and this job gets movies-0017-2."""
        return jobs.Folder(fsops.unique_path(self.cfg.workspace_dir / job.name))

    def stage(self, job: Job, folder: jobs.Folder, source: Path, script: Script,
              tracked: bool) -> Tuple[int, int]:
        """Copy the job's files into folder/input. Returns (files staged, real copies made).

        tracked: the files come from the input folder and are remembered (a real job),
        rather than from a dry run's source.
        """
        folder.create()
        jobs.snapshot(script.folder, folder)
        copies = 0
        done: List[Settled] = []
        try:
            for p in self.db.passes.taken(job.id):
                original = source / p.path
                if not is_still(p, original):
                    self._drop(job, p, gone=not os.path.lexists(original), tracked=tracked)
                    continue
                try:
                    found, was_copy = self._copy(p, original, folder.input / p.path)
                except fsops.StagingError:
                    raise
                except OSError as exc:      # anything else: say which file
                    raise fsops.StagingError(f"can't copy {original}: {exc.strerror}") from exc
                done.append(found)
                copies += was_copy
                if self.beat is not None:
                    self.beat()
        finally:
            # The copies' identities, in one commit: how the job's files are followed. (Cut
            # off before this, the job is staged again from scratch: nothing's lost.)
            with self.db.transaction():
                for found in done:
                    self._record(found)
        if copies:
            self.alert("copies", f"{self.cfg.name}: real copies, not reflinks",
                       f"{job.name}: {copies} files were copied in full because "
                       f"{folder.root.parent} can't make reflinks. That costs space and time.")
        return len(done), copies

    def _copy(self, p: Pass, original: Path, dst: Path) -> Tuple[Settled, bool]:
        """One original copied into the job, and what that told us about it."""
        hashing = self.cfg.hash != NO_HASH
        copied, sha256 = content.stage(original, dst, self.cfg.staging, keep=hashing, beat=self.beat)
        ends = content.fingerprint(dst)
        if hashing:
            sha256 = sha256 or content.known(dst) or self._hashed_on_arrival(p, original)
            if sha256:
                content.mark(dst, sha256, ends)
        return Settled(p, jobs.identity(dst), fsops.generation(original), ends, sha256), copied

    def _hashed_on_arrival(self, p: Pass, original: Path) -> Optional[str]:
        """The hash taken while it waited (greedy), if nothing has touched the file since."""
        row = self.db.files.by_id(p.file_id)
        try:
            return row.sha256 if row and original.stat().st_ctime_ns == row.ctime_ns else None
        except OSError:
            return None

    def _record(self, found: Settled) -> None:
        p = found.taken
        self.db.passes.staged(p.id, *found.copy)
        self.db.files.settled(p.file_id, found.generation, found.fingerprint)
        if found.sha256 and found.sha256 != p.original_sha256:
            self.db.files.hashed(p.file_id, found.sha256)

    def _drop(self, job: Job, p: Pass, gone: bool, tracked: bool) -> None:
        self.db.passes.drop(p.id)
        if not tracked:
            self.db.files.discard(p.file_id)
        elif self.db.files.by_id(p.file_id).state == FileState.IN_JOB:
            if gone:
                self.db.files.gone(p.file_id)
            else:
                self.db.files.set_state([p.file_id], FileState.WAITING)
        self.db.history.add("left the job", job.name,
                            f"{p.path}: {'gone' if gone else 'changed'} before it was copied")

    def restage(self, job: Job, folder: jobs.Folder, source: Path, script: Script,
                tracked: bool) -> Tuple[int, int]:
        """Build an interrupted job's folder again, keeping copies whose originals have left."""
        old = None
        if folder.root.exists():
            old = jobs.Folder(fsops.unique_path(folder.root.with_name(folder.root.name + ".old")))
            os.rename(folder.root, old.root)
        t = jobs.trace(old) if old else jobs.Trace()
        processor = script.folder
        if old and fsops.inside(processor, folder.root):     # the job's own copy, moved aside
            processor = old.root / processor.relative_to(folder.root)
        try:
            folder.create()
            jobs.snapshot(processor, folder)
            staged = copies = 0
            before = self.db.passes.taken(job.id)
            self.db.passes.start_over(job.id)           # also forgets the old copies
            for p in before:
                if p.outcome == Outcome.LOST:
                    continue
                original = source / p.path
                dst = folder.input / p.path
                src, how = jobs.raw_source(p.copy if old else (None, None), p.size, p.mtime_ns,
                                           t, old or folder, original, p.original_inode,
                                           include_output=True)
                if src is None:
                    self.db.passes.decide(p.id, Outcome.LOST, note="interrupted, and " + how)
                    continue
                if how == jobs.FRESH and is_still(p, original):
                    found, was_copy = self._copy(p, original, dst)
                    self._record(found)
                    copies += was_copy
                else:
                    copies += jobs.take(src, how, dst, self.cfg.staging)
                    self.db.passes.staged(p.id, *jobs.identity(dst))
                if how == jobs.CHANGED_COPY:
                    self.db.history.add("restaged a changed copy", job.name,
                                        f"{p.path}: the original has left the input folder")
                staged += 1
        finally:
            if old:
                old.remove()
        return staged, copies


def is_still(p: Pass, original: Path) -> bool:
    """The original is there, and it's the file the job was given."""
    try:
        st = original.lstat()
    except OSError:
        return False
    return (st.st_ino, st.st_size, st.st_mtime_ns) == (p.original_inode, p.size, p.mtime_ns)


def gather(source: Path, temp_patterns, limit: Optional[int]) -> List[fsops.Entry]:
    """A dry run's files: everything under source (temp and hidden files left out),
    at most limit of them, never splitting a release folder."""
    from .inventory import batch
    errors: List[str] = []
    files, _temps = fsops.walk(source, temp_patterns, errors)
    if errors:
        raise fsops.StagingError("can't read all of " + str(source) + ": " + "; ".join(errors[:3]))
    entries = [files[k] for k in sorted(files)]
    if limit:
        entries = batch(entries, limit)
    return entries
