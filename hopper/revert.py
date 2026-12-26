"""Revert: takes what a finished job placed back out of the output folder.

Reverting a job undoes its placing: each file the job put in the output
folder is set aside **raw** in the job's folder in the unprocessed folder
(``_unprocessed/movies-0017/``), at the path it arrived with, and ``why.txt``
says where it was in the library. It's as if the processor had left the file: a
leftover like any other, so ``retry`` sends it through again (revert, then
retry, is "do it again") and you can sort it by hand.

What revert takes, and where it puts it:

- an input the job **processed** (placed): "raw" means as it arrived, so in order
  (as ``jobs.raw_source`` chooses for any leftover):

  1. the placed file itself, moved, if the processor didn't change it (same size and
     modification time as the original: a FileBot rename);
  2. else a fresh copy of the original, if it's still in the input folder as the
     job took it, and the placed file (the processor's changed copy: beets' tags) is
     removed;
  3. else the placed file, moved, changed as it is: it's the only copy left.

- an input the job **consumed** (the processor made something from it and deleted
  it, like an encode's source): a fresh copy of the original, if it's still in
  the input folder. The extra it became is reverted too, so the source and its
  encode end up side by side.
- a file the processor **made** (an extra) and the job placed: moved to the job's
  unprocessed folder under ``.revert/``: it has no original to go back as.

Duplicates placed nothing, and leftovers are already in the unprocessed
folder, so there's nothing to revert for them.

The rules it keeps:

- **Only what's still the job's.** A placed file is taken only if the file at its
  place in the output folder is still the one the job put there (inode and
  generation): one moved, replaced, or taken by a later hopper since stays where
  it is, and the plan says why ("stuck").
- **The input folder is never touched.** Revert only reads originals from it.
- **Nothing is overwritten**, and nothing is lost: every step leaves the file in
  the output folder or in the unprocessed folder, never neither.
- **Every step can run twice.** Each file is marked ``reverting`` (with where it's
  going and where it was) before it moves, and carrying out checks what's done
  first, so a revert cut off by a restart is finished by the request's replay or
  by the manager when it starts again (``resume``).
- Folders left empty in the output folder by a reverted file are removed, up to
  the output folder itself.

A job is reverted where it worked: if the hopper's folders have been changed
since, the ones it had then are the ones looked at.

Postprocess steps don't run again: a revert changes the library, and the
steps that delete (``delete``, ``cleanup``) aren't for that. Run them with
``hopper post`` if you want them (Jellyfin notices removals by itself).
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional, Sequence

from . import content, fsops, jobs
from .config import Config
from .db import Database
from .model import KIND_JOB, Job, JobState, Outcome, Pass
from .post import Post
from .publisher import REVERTED, write_why
from .spec import contract, move
from .spec.settings import NO_HASH

# What revert does with each file (a Step's action)
REVERT = "revert"          # taken out of the output folder (or copied afresh), into unprocessed
STUCK = "stuck"            # can't be: the reason says why; nothing happens to it
SKIP = "skip"              # nothing to revert: the job placed nothing for it

# How an input is set aside (a Step's how)
MOVED = "moved"            # the placed file, as it arrived
FRESH = "fresh"            # a fresh copy of the original
CHANGED = "changed"        # the placed file, changed by the processor: the original has gone

FILE = "file"
EXTRA = "extra"


class RevertError(Exception):
    """A revert that can't happen at all: says why."""


@dataclass
class Step:
    """What revert does (or would do) with one file."""
    kind: str                       # file (an input) or extra (a file the processor made)
    path: str                       # an input's path where it arrived; an extra's in output/
    action: str                     # revert | stuck | skip
    library: Optional[str] = None   # where it is in the output folder
    to: Optional[str] = None        # where it goes, relative to the unprocessed folder
    how: Optional[str] = None       # moved | fresh | changed (inputs)
    why: Optional[str] = None       # for stuck and skip

    def as_dict(self) -> dict:
        return asdict(self)


class Reverter:
    def __init__(self, db: Database, cfg: Config, post: Post):
        self.db = db
        self.cfg = cfg
        self.post = post

    # -- what would happen --------------------------------------------------------------------

    def check(self, job: Job) -> None:
        if job.kind != KIND_JOB:
            raise RevertError("a dry run places nothing, so there's nothing to revert")
        if job.state not in JobState.FINISHED:
            raise RevertError(f"{job.name} hasn't finished yet ({job.state})")
        folder = self.where(job).unprocessed_dir
        if not folder.is_dir():
            raise RevertError(f"the unprocessed folder {folder} isn't there")

    def where(self, job: Job) -> Config:
        """The hopper with the folders the job worked in."""
        return self.cfg.as_of(job.hopper)

    def folder_for(self, job: Job) -> Path:
        """The job's folder in the unprocessed folder: the one its records name, else a new
        one under its name (with a suffix if that's taken by a folder nobody records)."""
        return self.post.recorded_folder(job) or fsops.unique_path(
            self.where(job).unprocessed_dir / job.name)

    def plan(self, job: Job, files: Optional[Sequence[str]] = None,
             extras: Optional[Sequence[str]] = None) -> List[Step]:
        """What reverting would do, file by file, changing nothing.

        With neither files nor extras, everything the job placed (and consumed inputs
        whose originals are still there). With either, only the ones named: inputs by
        their path where they arrived, extras by their path in output/. Named ones that
        can't be reverted are in the plan too, saying why.
        """
        self.check(job)
        everything = files is None and extras is None
        folder = self.folder_for(job)
        steps: List[Step] = []
        passes = self.db.passes.for_job(job.id)
        for kind, asked, missing in ((FILE, files, f"{job.name} had no input"),
                                     (EXTRA, extras, f"{job.name}'s script made no")):
            rows = {p.path: p for p in passes if p.made == (kind == EXTRA)}
            for path in (list(rows) if everything else list(asked or [])):
                p = rows.get(path)
                if p is None:
                    steps.append(Step(kind, path, STUCK, why=f"{missing} {path}"))
                    continue
                step = self._plan_one(job, p, folder)
                if step.action != SKIP or not everything:
                    steps.append(step)
        return steps

    def _plan_one(self, job: Job, p: Pass, folder: Path) -> Step:
        """What reverting one of the job's files would do."""
        kind = EXTRA if p.made else FILE
        cfg = self.where(job)
        to = f"{folder.name}/{REVERTED}/{p.path}" if p.made else f"{folder.name}/{p.path}"
        if p.outcome == Outcome.REVERTING:
            return Step(kind, p.path, REVERT, p.reverted_from, p.current_path,
                        why="being reverted already (interrupted): this finishes it")
        taken = f"the unprocessed folder already has {to}" if os.path.lexists(cfg.unprocessed_dir / to) else None
        if p.outcome == Outcome.CONSUMED:
            if not self._original_is_taken(cfg, p):
                return Step(kind, p.path, SKIP, why=f"{p.why or 'consumed'}, and the "
                            "original has left the input folder")
            return Step(kind, p.path, STUCK, why=taken) if taken else Step(kind, p.path, REVERT, None, to, FRESH)
        if p.outcome != Outcome.PROCESSED or not p.current_path:
            return Step(kind, p.path, SKIP, why=_nothing_placed(p.outcome, p.reverted_at))
        if p.made and p.inode is None:
            return Step(kind, p.path, STUCK, p.current_path,
                        why="placed before hopper kept the identity of the files a script "
                            "makes, so it can't tell it's still this job's: move it by hand")
        placed = cfg.output_dir / p.current_path
        stuck = self._ours(cfg, placed, p.copy) or taken
        if stuck:
            return Step(kind, p.path, STUCK, p.current_path, why=stuck)
        return Step(kind, p.path, REVERT, p.current_path, to, None if p.made else self._how(cfg, p, placed))

    @staticmethod
    def _ours(cfg: Config, placed: Path, ident: jobs.Ident) -> Optional[str]:
        """None if placed is still the file the job put there, else why not."""
        found = jobs.identity(placed)
        if found[0] is None:
            rel = placed.relative_to(cfg.output_dir)
            return (f"no longer in the output folder as {rel}: moved, deleted or taken by "
                    "a later hopper since")
        if not jobs.same_identity(found, ident) or not placed.is_file():
            rel = placed.relative_to(cfg.output_dir)
            return f"{rel} in the output folder is a different file now"
        return None

    def _how(self, cfg: Config, p: Pass, placed: Path) -> str:
        """Where a placed input's raw self comes from (see the module's docstring)."""
        if self._is_raw(p, placed):
            return MOVED
        return FRESH if self._original_is_taken(cfg, p) else CHANGED

    @staticmethod
    def _original_is_taken(cfg: Config, p: Pass) -> bool:
        """The original is still in the input folder, the file the job took."""
        try:
            st = (cfg.input_dir / p.path).lstat()
        except OSError:
            return False
        return (st.st_ino, st.st_size, st.st_mtime_ns) == (p.original_inode, p.size, p.mtime_ns)

    # -- doing it -----------------------------------------------------------------------------

    def revert(self, job: Job, files: Optional[Sequence[str]] = None,
               extras: Optional[Sequence[str]] = None, by: str = "?") -> List[Step]:
        """Revert (all of, or the named files of) a finished job. Returns the plan as carried
        out: a step that turned out not to be possible when it came to it is stuck."""
        steps = self.plan(job, files, extras)
        ids = {(EXTRA if p.made else FILE, p.path): p.id for p in self.db.passes.for_job(job.id)}
        with self.db.transaction():                 # record every move before making any
            for s in steps:
                if s.action == REVERT and not s.why:    # s.why: marked already, interrupted
                    self.db.passes.reverting(ids[s.kind, s.path], s.to, s.library)
        done = self.resume(job, by, quiet=True)
        by_key = {(d.kind, d.path): d for d in done}
        result = [by_key.pop((s.kind, s.path), s) for s in steps]
        result += list(by_key.values())             # an earlier revert's, finished now
        self._finish(job, [s for s in result if s.action == REVERT], by)
        return result

    def resume(self, job: Job, by: str = "a revert interrupted by a restart",
               quiet: bool = False) -> List[Step]:
        """Carry out every move recorded for this job and not finished yet."""
        cfg = self.where(job)
        done = [self._carry_made(cfg, job, p, by) if p.made else self._carry_file(cfg, job, p, by)
                for p in self.db.passes.for_job(job.id) if p.outcome == Outcome.REVERTING]
        if not quiet and done:
            self._finish(job, [s for s in done if s.action == REVERT], by)
        return done

    def _carry_file(self, cfg: Config, job: Job, p: Pass, by: str) -> Step:
        dest = cfg.unprocessed_dir / p.current_path
        lib = p.reverted_from
        if lib is None:                                         # a consumed input
            if not os.path.lexists(dest):
                if not self._original_is_taken(cfg, p):
                    self.db.passes.not_reverted(p.id, Outcome.CONSUMED, None)
                    return Step(FILE, p.path, STUCK, why="the original has left the input "
                                "folder since")
                try:
                    self._copy(p, cfg.input_dir / p.path, dest)
                except (OSError, fsops.StagingError) as exc:
                    self.db.passes.not_reverted(p.id, Outcome.CONSUMED, None)
                    return Step(FILE, p.path, STUCK, why=f"can't copy the original: {exc}")
            self.db.passes.reverted(p.id, by, f"reverted: a fresh copy of the original, which {job.script} "
                                    "had made into something else")
            return Step(FILE, p.path, REVERT, None, p.current_path, FRESH)

        placed = cfg.output_dir / lib
        ours = jobs.same_identity(jobs.identity(placed), p.copy) and placed.is_file()
        try:
            if os.path.lexists(dest):
                # Moved or copied before an interruption. Copied: the job's changed copy
                # may still be in the output folder; moved: cut off between publish's link
                # and unlink, the same file has both names. Either way, it goes.
                how = self._how_done(p, dest)
                if how == FRESH and not self._is_raw(p, dest):
                    # Not our copy: someone else's file has that name. Leave both alone.
                    self.db.passes.not_reverted(p.id, Outcome.PROCESSED, lib)
                    return Step(FILE, p.path, STUCK, lib, why="the unprocessed folder already "
                                f"has a different {p.current_path}")
                if ours:
                    placed.unlink()
            elif ours:
                how = self._how(cfg, p, placed)
                if how == FRESH:
                    try:
                        self._copy(p, cfg.input_dir / p.path, dest)
                    except fsops.StagingError:
                        how = CHANGED                 # no reflinks allowed: keep its own copy
                if how == FRESH:
                    placed.unlink()
                else:
                    fsops.publish(placed, dest)       # keeps its inode, never replaces
            else:
                self.db.passes.not_reverted(p.id, Outcome.PROCESSED, lib)
                why = self._ours(cfg, placed, p.copy) or "changed since"
                return Step(FILE, p.path, STUCK, lib, why=why)
        except OSError as exc:
            return self._failed_file(p, by, lib, placed, dest, exc)
        self._prune(cfg, placed)
        note = {MOVED: "", FRESH: f" (a fresh copy of the original: {job.script} had changed the "
                "job's copy)", CHANGED: f" (the job's copy, changed by {job.script}: the original "
                "has left the input folder)"}[how]
        self.db.passes.reverted(p.id, by, f"reverted: was {lib} in the output folder{note}")
        return Step(FILE, p.path, REVERT, lib, p.current_path, how)

    @staticmethod
    def _is_raw(p: Pass, path: Path) -> bool:
        """path holds the input as it arrived (a copy keeps size and modification time)."""
        try:
            st = path.stat()
        except OSError:
            return False
        return (st.st_size, st.st_mtime_ns) == (p.size, p.mtime_ns)

    def _how_done(self, p: Pass, dest: Path) -> str:
        """How an input already in its revert destination got there."""
        if not jobs.same_identity(jobs.identity(dest), p.copy):
            return FRESH
        return MOVED if self._is_raw(p, dest) else CHANGED

    def _failed_file(self, p: Pass, by: str, lib: str, placed: Path, dest: Path, exc: OSError) -> Step:
        """Something refused part way (permissions, a full disk): put things back as they were,
        so the file is in exactly one place and the record says which."""
        if os.path.lexists(placed) and os.path.lexists(dest):
            try:
                dest.unlink()                       # a copy, or a second link to placed
            except OSError:
                pass
        if os.path.lexists(placed) or not os.path.lexists(dest):
            self.db.passes.not_reverted(p.id, Outcome.PROCESSED, lib)
        else:                                       # it moved after all
            self.db.passes.reverted(p.id, by, f"reverted: was {lib} in the output folder")
            return Step(FILE, p.path, REVERT, lib, p.current_path, MOVED)
        return Step(FILE, p.path, STUCK, lib, why=f"{exc.strerror or exc}: {exc.filename or ''}")

    def _carry_made(self, cfg: Config, job: Job, p: Pass, by: str) -> Step:
        dest = cfg.unprocessed_dir / p.current_path
        lib = p.reverted_from or p.path
        placed = cfg.output_dir / lib
        ours = jobs.same_identity(jobs.identity(placed), p.copy) and placed.is_file()
        try:
            if os.path.lexists(dest):
                if not jobs.same_identity(jobs.identity(dest), p.copy):
                    self.db.passes.not_reverted(p.id, Outcome.PROCESSED, lib)     # someone else's file
                    return Step(EXTRA, p.path, STUCK, lib, why="the unprocessed folder already "
                                f"has a different {p.current_path}")
                if ours:                            # cut off between link and unlink
                    placed.unlink()
            else:
                if not ours:
                    self.db.passes.not_reverted(p.id, Outcome.PROCESSED, lib)
                    return Step(EXTRA, p.path, STUCK, lib,
                                why=self._ours(cfg, placed, p.copy) or "changed since")
                fsops.publish(placed, dest)
        except OSError as exc:
            if not os.path.lexists(placed) and os.path.lexists(dest):
                pass                                # it moved after all
            else:
                if os.path.lexists(placed) and os.path.lexists(dest):
                    try:
                        dest.unlink()               # a second link to placed: one place only
                    except OSError:
                        pass
                self.db.passes.not_reverted(p.id, Outcome.PROCESSED, lib)
                return Step(EXTRA, p.path, STUCK, lib, why=f"{exc.strerror or exc}")
        self._prune(cfg, placed)
        self.db.passes.reverted(p.id, by, f"reverted: made by {job.script}, was {lib} in the output folder")
        return Step(EXTRA, p.path, REVERT, lib, p.current_path)

    def _copy(self, p: Pass, src: Path, dest: Path) -> None:
        """A fresh copy of an original at dest (a reflink when it can be), under a hidden name
        first so dest only ever holds a whole file. Never over anything."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".hopper-{dest.name}.tmp")
        tmp.unlink(missing_ok=True)
        _copied, sha256 = content.stage(src, tmp, self.cfg.staging, keep=self.cfg.hash != NO_HASH)
        try:
            fsops.publish(tmp, dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        if sha256:
            content.mark(dest, sha256, p.fingerprint)
            self.db.files.hashed(p.file_id, sha256)

    def _prune(self, cfg: Config, placed: Path) -> None:
        """Remove the folders a reverted file leaves empty, up to the output folder. A
        splitter's branches stay (the folders move's rules name): other hoppers watch them,
        and a watched folder that goes is an alarm."""
        root = cfg.output_dir
        runs = self.cfg.process
        kept = {root / name for name in move.branches(runs.arguments)} \
            if runs.source.kind == contract.STANDARD else set()
        parent = placed.parent
        while parent != root and parent not in kept and fsops.inside(parent, root):
            try:
                parent.rmdir()
            except OSError:
                return
            parent = parent.parent

    def _finish(self, job: Job, reverted: List[Step], by: str) -> None:
        """After moving: the job's note, its CHANGES file, the history."""
        if not reverted:
            return
        folder = self.post.recorded_folder(job)
        if folder is not None and folder.is_dir():
            write_why(folder, job, self.db)
        self.post.write_changes(job)
        n = len(reverted)
        self.db.history.add("reverted", job.name,
                            f"{n} file{'s' if n != 1 else ''} taken out of {self.where(job).output_dir}"
                            f" into {folder} (by {by})")


def _nothing_placed(outcome: Optional[str], reverted: Optional[str]) -> str:
    if reverted:
        return f"reverted already ({reverted})"
    return {
        Outcome.DUPLICATE: "a duplicate: the job placed nothing (an identical file was "
                           "already there)",
        Outcome.UNPROCESSED: "unprocessed: already in the unprocessed folder",
        Outcome.TRASHED: "trashed: thrown away by cleanup, nothing to bring back",
        Outcome.CLEARED: "cleared: taken out of the unprocessed folder since",
        Outcome.LOST: "lost: there's no copy of it anywhere",
        Outcome.RETRIED: "retried: sent through again",
    }.get(outcome or "", f"{outcome or 'undecided'}: nothing placed")
