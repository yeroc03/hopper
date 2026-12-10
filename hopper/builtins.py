"""Built-ins: the postprocess steps hopper does itself.

Deleting is hopper's job, never a script's: hopper knows each input's identity
and outcome, and it is the only thing that changes files. So the two steps
that delete are built in, and named in ``HOPPER_POSTPROCESS`` like any other
step: ``cleanup; delete; notify``.

They are one operation on two folders: remove this job's files that match
some globs. A step's globs name what it acts on, as a shell command's
arguments do (``rm *.nfo``), and match as globs do everywhere in hopper
(``hopper.globs``): ``*.nfo`` is a name at any depth, ``Sample/**`` everything
in a Sample folder, a leading ``/`` anchors at the top; case is ignored.

``delete [glob ...]`` removes the **originals** of this job's inputs from the
input folder: by default (``*``) all of them. Each is removed only if it is
still the file the job took (inode, size and modification time), so a new
download that has since taken its name stays: it hasn't been processed.
Every original then still has its counterpart: placed in the output folder,
a duplicate of something there, left raw in the unprocessed folder, or
consumed by the processor on purpose.

``cleanup [glob ...]`` deletes this job's **leftovers** in the unprocessed
folder that match, and nothing else: never a placed file, never an original.
The globs are its arguments, else ``CLEANUP_PATTERNS`` (separated by spaces),
else ``DEFAULT_PATTERNS``. Each file it deletes is recorded as ``trashed``.

Either alone loses nothing. Together they're the one combination that removes
files for good: a junk leftover's original and its only copy both go. That's
asked for, and recorded (the file's name, the glob it matched, when), so it's
gone but never unaccounted for.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, List, Mapping, Optional, Sequence, Tuple

from . import fsops
from .globs import matching
from .config import Config
from .db import Database
from .model import Extra, Job, JobFile, Outcome
from .publisher import count_outcomes

DEFAULT_PATTERNS = ("*.nfo", "*.sfv", "*.srr", "*.url", "*.lnk", "*.exe", "*.md5", "*.par2",
                    "Thumbs.db", ".DS_Store", "*sample.*", "*sample/**")

# Inputs whose originals delete leaves alone whatever the globs: a lost input
# has no original, a retried one is waiting to be processed again, and one
# being reverted may be about to be copied from it.
NOT_DELETED = (Outcome.LOST, Outcome.RETRIED, Outcome.REVERTING, None)


class BuiltinError(Exception):
    """A built-in step that can't do what it was asked: the job carries on."""


class Builtins:
    def __init__(self, db: Database, cfg: Config, env: Optional[Mapping[str, str]] = None,
                 alert: Optional[Callable[[str, str, str], None]] = None):
        self.db = db
        self.cfg = cfg
        self.env = dict(os.environ if env is None else env)
        self.alert = alert or (lambda key, title, message: None)

    def run(self, job: Job, name: str, args: Sequence[str]) -> str:
        """Do one built-in step for a finished job. Returns what it did, in words."""
        if name == "delete":
            return self.delete(job, args)
        if name == "cleanup":
            return self.cleanup(job, args)
        raise BuiltinError(f"no built-in called {name!r}")

    # -- delete ----------------------------------------------------------------------------------

    def delete(self, job: Job, args: Sequence[str]) -> str:
        globs = tuple(args) or ("*",)
        source = self.cfg.input_dir
        removed: List[JobFile] = []
        kept = []
        try:
            for jf in self.db.job_files.for_job(job.id):
                if jf.outcome in NOT_DELETED or jf.removed or not matching(jf.path, globs):
                    continue
                original = source / jf.path
                try:
                    st = original.lstat()
                except FileNotFoundError:
                    continue                              # already gone: nothing to do
                if (st.st_ino, st.st_size, st.st_mtime_ns) != (jf.inode, jf.size, jf.mtime_ns):
                    kept.append(jf.path)                  # a new file under the same name
                    continue
                original.unlink()
                removed.append(jf)
        finally:
            with self.db.transaction():                   # what was removed, in one commit
                for jf in removed:
                    self.db.job_files.mark_removed(job.id, jf.path)
                    row = self.db.files.get(jf.path)
                    if row is not None and row.inode == jf.inode:
                        self.db.files.gone(row.id)
        for top in {fsops.top_name(jf.path) for jf in removed}:   # release folders left empty
            folder = source / top
            if folder.is_dir():
                fsops.remove_empty_dirs(folder, keep_root=False)
        message = f"removed {len(removed)} originals from {source}"
        if kept:
            message += f"; kept {len(kept)} that changed since the job took them"
        self.db.history.add("deleted originals", job.name, message)
        return message

    # -- cleanup ---------------------------------------------------------------------------------

    def cleanup(self, job: Job, args: Sequence[str]) -> str:
        if args:
            patterns = tuple(args)
        elif self.env.get("CLEANUP_PATTERNS", "").strip():
            patterns = tuple(self.env["CLEANUP_PATTERNS"].split())
        else:
            patterns = DEFAULT_PATTERNS
        root = self.cfg.unprocessed_dir
        inputs: List[Tuple[JobFile, str]] = []           # what was deleted, and the glob
        made: List[Tuple[Extra, str]] = []
        try:
            for jf in self.db.job_files.for_job(job.id):
                if jf.outcome != Outcome.UNPROCESSED or not jf.final_path:
                    continue
                pattern = matching(jf.path, patterns)
                if pattern and _unlink(root / jf.final_path):
                    inputs.append((jf, pattern))
            for x in self.db.extras.for_job(job.id):
                if x.outcome != Outcome.UNPROCESSED or not x.final_path:
                    continue
                pattern = matching(x.path, patterns)
                if pattern and _unlink(root / x.final_path):
                    made.append((x, pattern))
        finally:
            with self.db.transaction():
                for jf, pattern in inputs:
                    self.db.job_files.decide(job.id, jf.path, Outcome.TRASHED, jf.final_path,
                                             f"deleted by cleanup ({pattern})")
                for x, pattern in made:
                    self.db.extras.add(job.id, x.path, Outcome.TRASHED,
                                       f"deleted by cleanup ({pattern})", x.final_path)
                trashed = len(inputs) + len(made)
                if trashed:
                    self.db.jobs.update(job.id, counts=count_outcomes(self.db, job.id))
                    self.db.history.add("trashed", job.name,
                                        f"cleanup deleted {trashed} leftovers")
        return f"deleted {trashed} leftovers"


def _unlink(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
