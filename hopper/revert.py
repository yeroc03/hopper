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
  unprocessed folder under ``_extras/``, as a clashing extra is.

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

Postprocess steps don't run again: a revert changes the library, and the
steps that delete (``delete``, ``cleanup``) aren't for that. Run them with
``hopper post`` if you want them (Jellyfin notices removals by itself).
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional, Sequence

from . import fsops, jobs
from .config import Config
from .db import Database
from .model import KIND_JOB, Extra, Job, JobFile, JobState, Outcome
from .post import Post
from .publisher import EXTRAS, count_outcomes, write_why
from .spec import contract, move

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
        if not self.cfg.unprocessed_dir.is_dir():
            raise RevertError(f"the unprocessed folder {self.cfg.unprocessed_dir} isn't there")

    def folder_for(self, job: Job) -> Path:
        """The job's folder in the unprocessed folder: the one its records name, else a new
        one under its name (with a suffix if that's taken by a folder nobody records)."""
        return self.post.recorded_folder(job) or fsops.unique_path(
            self.cfg.unprocessed_dir / job.name)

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
        rows = {jf.path: jf for jf in self.db.job_files.for_job(job.id)}
        wanted = list(rows) if everything else list(files or [])
        for path in wanted:
            jf = rows.get(path)
            if jf is None:
                steps.append(Step(FILE, path, STUCK, why=f"{job.name} had no input {path}"))
                continue
            step = self._plan_file(job, jf, folder)
            if step.action != SKIP or not everything:
                steps.append(step)
        made = {x.path: x for x in self.db.extras.for_job(job.id)}
        wanted = list(made) if everything else list(extras or [])
        for path in wanted:
            x = made.get(path)
            if x is None:
                steps.append(Step(EXTRA, path, STUCK, why=f"{job.name}'s script made no {path}"))
                continue
            step = self._plan_extra(job, x, folder)
            if step.action != SKIP or not everything:
                steps.append(step)
        return steps

    def _plan_file(self, job: Job, jf: JobFile, folder: Path) -> Step:
        to = f"{folder.name}/{jf.path}"
        if jf.outcome == Outcome.REVERTING:
            return Step(FILE, jf.path, REVERT, jf.reverted_from, jf.final_path,
                        why="being reverted already (interrupted): this finishes it")
        if jf.outcome == Outcome.PROCESSED and jf.final_path:
            placed = self.cfg.output_dir / jf.final_path
            mine = self._ours(placed, (jf.staged_inode, jf.staged_gen))
            if mine is not None:
                return Step(FILE, jf.path, STUCK, jf.final_path, why=mine)
            if os.path.lexists(self.cfg.unprocessed_dir / to):
                return Step(FILE, jf.path, STUCK, jf.final_path,
                            why=f"the unprocessed folder already has {to}")
            return Step(FILE, jf.path, REVERT, jf.final_path, to, self._how(jf, placed))
        if jf.outcome == Outcome.CONSUMED:
            if not self._original_is_taken(jf):
                return Step(FILE, jf.path, SKIP, why=f"{jf.reason or 'consumed'}, and the "
                            "original has left the input folder")
            if os.path.lexists(self.cfg.unprocessed_dir / to):
                return Step(FILE, jf.path, STUCK, why=f"the unprocessed folder already has {to}")
            return Step(FILE, jf.path, REVERT, None, to, FRESH)
        return Step(FILE, jf.path, SKIP, why=_nothing_placed(jf.outcome, jf.reverted))

    def _plan_extra(self, job: Job, x: Extra, folder: Path) -> Step:
        to = f"{folder.name}/{EXTRAS}/{x.path}"
        if x.outcome == Outcome.REVERTING:
            return Step(EXTRA, x.path, REVERT, x.reverted_from, x.final_path,
                        why="being reverted already (interrupted): this finishes it")
        if x.outcome != Outcome.PROCESSED or not x.final_path:
            return Step(EXTRA, x.path, SKIP, why=_nothing_placed(x.outcome, x.reverted))
        if x.inode is None:
            return Step(EXTRA, x.path, STUCK, x.final_path,
                        why="placed before hopper kept the identity of the files a script "
                            "makes, so it can't tell it's still this job's: move it by hand")
        mine = self._ours(self.cfg.output_dir / x.final_path, (x.inode, x.gen))
        if mine is not None:
            return Step(EXTRA, x.path, STUCK, x.final_path, why=mine)
        if os.path.lexists(self.cfg.unprocessed_dir / to):
            return Step(EXTRA, x.path, STUCK, x.final_path,
                        why=f"the unprocessed folder already has {to}")
        return Step(EXTRA, x.path, REVERT, x.final_path, to)

    def _ours(self, placed: Path, ident: jobs.Ident) -> Optional[str]:
        """None if placed is still the file the job put there, else why not."""
        found = jobs.identity(placed)
        if found[0] is None:
            rel = placed.relative_to(self.cfg.output_dir)
            return (f"no longer in the output folder as {rel}: moved, deleted or taken by "
                    "a later hopper since")
        if not jobs.same_identity(found, ident) or not placed.is_file():
            rel = placed.relative_to(self.cfg.output_dir)
            return f"{rel} in the output folder is a different file now"
        return None

    def _how(self, jf: JobFile, placed: Path) -> str:
        """Where a placed input's raw self comes from (see the module's docstring)."""
        st = placed.stat()
        if (st.st_size, st.st_mtime_ns) == (jf.size, jf.mtime_ns):
            return MOVED
        if self._original_is_taken(jf):
            return FRESH
        return CHANGED

    def _original_is_taken(self, jf: JobFile) -> bool:
        """The original is still in the input folder, the file the job took."""
        try:
            st = (self.cfg.input_dir / jf.path).lstat()
        except OSError:
            return False
        return (st.st_ino, st.st_size, st.st_mtime_ns) == (jf.inode, jf.size, jf.mtime_ns)

    # -- doing it -----------------------------------------------------------------------------

    def revert(self, job: Job, files: Optional[Sequence[str]] = None,
               extras: Optional[Sequence[str]] = None, by: str = "?") -> List[Step]:
        """Revert (all of, or the named files of) a finished job. Returns the plan as carried
        out: a step that turned out not to be possible when it came to it is stuck."""
        steps = self.plan(job, files, extras)
        with self.db.transaction():                 # record every move before making any
            for s in steps:
                if s.action != REVERT or s.why:     # s.why: marked already, interrupted
                    continue
                if s.kind == FILE:
                    self.db.job_files.set_reverting(job.id, s.path, s.to, s.library)
                else:
                    self.db.extras.set_reverting(job.id, s.path, s.to, s.library)
        done = self.resume(job, by, quiet=True)
        by_key = {(d.kind, d.path): d for d in done}
        result = [by_key.pop((s.kind, s.path), s) for s in steps]
        result += list(by_key.values())             # an earlier revert's, finished now
        self._finish(job, [s for s in result if s.action == REVERT], by)
        return result

    def resume(self, job: Job, by: str = "a revert interrupted by a restart",
               quiet: bool = False) -> List[Step]:
        """Carry out every move recorded for this job and not finished yet."""
        done: List[Step] = []
        for jf in self.db.job_files.for_job(job.id):
            if jf.outcome == Outcome.REVERTING:
                done.append(self._carry_file(job, jf, by))
        for x in self.db.extras.for_job(job.id):
            if x.outcome == Outcome.REVERTING:
                done.append(self._carry_extra(job, x, by))
        if not quiet and done:
            self._finish(job, [s for s in done if s.action == REVERT], by)
        return done

    def _carry_file(self, job: Job, jf: JobFile, by: str) -> Step:
        dest = self.cfg.unprocessed_dir / jf.final_path
        staged = (jf.staged_inode, jf.staged_gen)
        script = job.process_script or "the process script"
        lib = jf.reverted_from
        if lib is None:                                         # a consumed input
            if not os.path.lexists(dest):
                if not self._original_is_taken(jf):
                    self.db.job_files.unrevert(job.id, jf.path, Outcome.CONSUMED, None)
                    return Step(FILE, jf.path, STUCK, why="the original has left the input "
                                "folder since")
                try:
                    self._copy(self.cfg.input_dir / jf.path, dest)
                except (OSError, fsops.StagingError) as exc:
                    self.db.job_files.unrevert(job.id, jf.path, Outcome.CONSUMED, None)
                    return Step(FILE, jf.path, STUCK, why=f"can't copy the original: {exc}")
            self.db.job_files.set_reverted(job.id, jf.path, (
                f"reverted by {by}: a fresh copy of the original, which {script} had made "
                "into something else"))
            return Step(FILE, jf.path, REVERT, None, jf.final_path, FRESH)

        placed = self.cfg.output_dir / lib
        ours = jobs.same_identity(jobs.identity(placed), staged) and placed.is_file()
        try:
            if os.path.lexists(dest):
                # Moved or copied before an interruption. Copied: the job's changed copy
                # may still be in the output folder; moved: cut off between publish's link
                # and unlink, the same file has both names. Either way, it goes.
                how = self._how_done(jf, dest)
                if how == FRESH and not self._is_raw(jf, dest):
                    # Not our copy: someone else's file has that name. Leave both alone.
                    self.db.job_files.unrevert(job.id, jf.path, Outcome.PROCESSED, lib)
                    return Step(FILE, jf.path, STUCK, lib, why="the unprocessed folder already "
                                f"has a different {jf.final_path}")
                if ours:
                    placed.unlink()
            elif ours:
                how = self._how(jf, placed)
                if how == FRESH:
                    try:
                        self._copy(self.cfg.input_dir / jf.path, dest)
                    except fsops.StagingError:
                        how = CHANGED                 # no reflinks allowed: keep its own copy
                if how == FRESH:
                    placed.unlink()
                else:
                    fsops.publish(placed, dest)       # keeps its inode, never replaces
            else:
                self.db.job_files.unrevert(job.id, jf.path, Outcome.PROCESSED, lib)
                why = self._ours(placed, staged) or "changed since"
                return Step(FILE, jf.path, STUCK, lib, why=why)
        except OSError as exc:
            return self._failed_file(job, jf, lib, placed, dest, staged, exc)
        self._prune(placed)
        note = {MOVED: "", FRESH: f" (a fresh copy of the original: {script} had changed the "
                "job's copy)", CHANGED: f" (the job's copy, changed by {script}: the original "
                "has left the input folder)"}[how]
        self.db.job_files.set_reverted(job.id, jf.path,
                                       f"reverted by {by}: was {lib} in the output folder{note}")
        return Step(FILE, jf.path, REVERT, lib, jf.final_path, how)

    @staticmethod
    def _is_raw(jf: JobFile, path: Path) -> bool:
        """path holds the input as it arrived (a copy keeps size and modification time)."""
        try:
            st = path.stat()
        except OSError:
            return False
        return (st.st_size, st.st_mtime_ns) == (jf.size, jf.mtime_ns)

    def _how_done(self, jf: JobFile, dest: Path) -> str:
        """How an input already in its revert destination got there."""
        if not jobs.same_identity(jobs.identity(dest), (jf.staged_inode, jf.staged_gen)):
            return FRESH
        st = dest.stat()
        return MOVED if (st.st_size, st.st_mtime_ns) == (jf.size, jf.mtime_ns) else CHANGED

    def _failed_file(self, job: Job, jf: JobFile, lib: str, placed: Path, dest: Path,
                     staged: jobs.Ident, exc: OSError) -> Step:
        """Something refused part way (permissions, a full disk): put things back as they were,
        so the file is in exactly one place and the record says which."""
        if os.path.lexists(placed) and os.path.lexists(dest):
            try:
                dest.unlink()                       # a copy, or a second link to placed
            except OSError:
                pass
        if os.path.lexists(placed) or not os.path.lexists(dest):
            self.db.job_files.unrevert(job.id, jf.path, Outcome.PROCESSED, lib)
        else:                                       # it moved after all
            self.db.job_files.set_reverted(job.id, jf.path, f"reverted: was {lib} in the "
                                           "output folder")
            return Step(FILE, jf.path, REVERT, lib, jf.final_path, MOVED)
        return Step(FILE, jf.path, STUCK, lib, why=f"{exc.strerror or exc}: {exc.filename or ''}")

    def _carry_extra(self, job: Job, x: Extra, by: str) -> Step:
        dest = self.cfg.unprocessed_dir / x.final_path
        lib = x.reverted_from or x.path
        placed = self.cfg.output_dir / lib
        script = job.process_script or "the process script"
        ours = jobs.same_identity(jobs.identity(placed), (x.inode, x.gen)) and placed.is_file()
        try:
            if os.path.lexists(dest):
                if not jobs.same_identity(jobs.identity(dest), (x.inode, x.gen)):
                    self.db.extras.unrevert(job.id, x.path, lib)     # someone else's file
                    return Step(EXTRA, x.path, STUCK, lib, why="the unprocessed folder already "
                                f"has a different {x.final_path}")
                if ours:                            # cut off between link and unlink
                    placed.unlink()
            else:
                if not ours:
                    self.db.extras.unrevert(job.id, x.path, lib)
                    return Step(EXTRA, x.path, STUCK, lib,
                                why=self._ours(placed, (x.inode, x.gen)) or "changed since")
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
                self.db.extras.unrevert(job.id, x.path, lib)
                return Step(EXTRA, x.path, STUCK, lib, why=f"{exc.strerror or exc}")
        self._prune(placed)
        self.db.extras.set_reverted(job.id, x.path,
                                    f"reverted by {by}: made by {script}, was {lib} in the "
                                    "output folder")
        return Step(EXTRA, x.path, REVERT, lib, x.final_path)

    def _copy(self, src: Path, dest: Path) -> None:
        """A fresh copy of src at dest (a reflink when it can be), under a hidden name first so
        dest only ever holds a whole file. Never over anything."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".hopper-{dest.name}.tmp")
        tmp.unlink(missing_ok=True)
        fsops.stage(src, tmp, self.cfg.staging)
        try:
            fsops.publish(tmp, dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _prune(self, placed: Path) -> None:
        """Remove the folders a reverted file leaves empty, up to the output folder. A
        splitter's branches stay (the folders move's rules name): other hoppers watch them,
        and a watched folder that goes is an alarm."""
        root = self.cfg.output_dir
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
        """After moving: the job's note, its CHANGES file, its counts, the history."""
        if not reverted:
            return
        folder = self.post.recorded_folder(job)
        if folder is not None and folder.is_dir():
            write_why(folder, job, self.db)
        self.post.write_changes(job)
        self.db.jobs.update(job.id, counts=count_outcomes(self.db, job.id))
        n = len(reverted)
        self.db.history.add("reverted", job.name,
                            f"{n} file{'s' if n != 1 else ''} taken out of {self.cfg.output_dir}"
                            f" into {folder} (by {by})")


def _nothing_placed(outcome: Optional[str], reverted: Optional[str]) -> str:
    if reverted:
        return f"reverted already ({reverted})"
    return {
        Outcome.DUPLICATE: "a duplicate: the job placed nothing (an identical file was "
                           "already there)",
        Outcome.UNPROCESSED: "unprocessed: already in the unprocessed folder",
        Outcome.TRASHED: "trashed: thrown away by cleanup, nothing to bring back",
        Outcome.CLEARED: "cleared: taken out of the unprocessed folder by hand",
        Outcome.LOST: "lost: there's no copy of it anywhere",
        Outcome.RETRIED: "retried: sent through again",
    }.get(outcome or "", f"{outcome or 'undecided'}: nothing placed")
