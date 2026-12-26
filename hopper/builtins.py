"""Built-ins: the postprocess steps hopper does itself.

Changing files is hopper's job, never a script's: hopper knows each input's identity
and outcome, and it is the only thing that changes files. So the steps that change
them are built in, and named in ``HOPPER_POSTPROCESS`` like any other step: ``clash;
cleanup; delete; notify``. ``clash`` places a file whose name was taken under another
one (``hopper.clash``); the other two delete.

Those two are one operation on two folders: remove this job's files that match
some globs. A step's globs name what it acts on, as a shell command's
arguments do (``rm *.nfo``), and match as globs do everywhere in hopper
(``hopper.spec.rules``): ``*.nfo`` is a name at any depth, ``Sample/**`` everything
in a Sample folder, a leading ``/`` anchors at the top; case is ignored.

``delete [glob ...]`` removes the **originals** of this job's inputs from the
input folder: by default (``*``) all of them. Each is removed only if it is
still the file the job took (inode, generation, size and modification time, and
its first and last MiB if anything else has touched it), so a new download that
has since taken its name stays: it hasn't been processed.
Every original then still has its counterpart: placed in the output folder,
a duplicate of something there, left raw in the unprocessed folder, or
consumed by the processor on purpose.

``cleanup [glob ...]`` deletes this job's **leftovers** in the unprocessed
folder that match, and nothing else: never a placed file, never an original.
The globs are its arguments, else ``CLEANUP_PATTERNS`` (separated by spaces),
else ``DEFAULT_PATTERNS``: junk, and everything in the clash folder. They match a
file's path in the job's folder there, which for one that arrived is where it
arrived. Each file it deletes is recorded as ``trashed``; a clash whose finished file
it deletes is still there as it arrived, and its record says so. What ``revert`` took
back (``.revert/``) goes only when your own globs name it.

Either alone loses nothing. Together they're the one combination that removes
files for good: a junk leftover's original and its only copy both go. That's
asked for, and recorded (the file's name, the glob it matched, when), so it's
gone but never unaccounted for.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, List, Mapping, Optional, Sequence, Tuple

from . import clash, content, fsops
from .config import Config
from .db import Database
from .model import Job, Outcome, Pass
from .publisher import CLASHES, REVERTED, finished_file, in_folder
from .spec.rules import RuleError, matching

DEFAULT_PATTERNS = ("*.nfo", "*.sfv", "*.srr", "*.url", "*.lnk", "*.exe", "*.md5", "*.par2",
                    "Thumbs.db", ".DS_Store", "*sample.*", "*sample/**", f"/{CLASHES}/**")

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
        if name == "clash":
            try:
                return clash.place(self.db, self.cfg, job, args)
            except RuleError as exc:
                raise BuiltinError(str(exc)) from None
        raise BuiltinError(f"no built-in called {name!r}")

    # -- delete ----------------------------------------------------------------------------------

    def delete(self, job: Job, args: Sequence[str]) -> str:
        globs = tuple(args) or ("*",)
        source = self.cfg.as_of(job.hopper).input_dir
        removed: List[Pass] = []
        kept = []
        try:
            for p in self.db.passes.taken(job.id):
                if p.outcome in NOT_DELETED or p.removed_at or not matching(p.path, globs):
                    continue
                original = source / p.path
                if not os.path.lexists(original):
                    continue                              # already gone: nothing to do
                if not self._is_what_it_took(p, original):
                    kept.append(p.path)                   # a new file under the same name
                    continue
                original.unlink()
                removed.append(p)
        finally:
            with self.db.transaction():                   # what was removed, in one commit
                for p in removed:
                    self.db.files.gone(p.file_id, removed=True)
        for top in {fsops.top_name(p.path) for p in removed}:   # release folders left empty
            folder = source / top
            if folder.is_dir():
                fsops.remove_empty_dirs(folder, keep_root=False)
        message = f"removed {len(removed)} originals from {source}"
        if kept:
            message += f"; kept {len(kept)} that changed since the job took them"
        self.db.history.add("deleted originals", job.name, message)
        return message

    def _is_what_it_took(self, p: Pass, original: Path) -> bool:
        """The original is still the very file the job worked on: the same inode (and not a
        recycled number), size and time. If anything else about it has been touched since, its
        first and last MiB have to be the same too: a tag can be rewritten in place, and the
        time put back. (The hopper before this one touches it when it marks what it placed.)"""
        try:
            st = original.lstat()
            if (st.st_ino, st.st_size, st.st_mtime_ns) != (p.original_inode, p.size, p.mtime_ns):
                return False
            if p.original_generation is not None and fsops.generation(original) not in (None, p.original_generation):
                return False
            row = self.db.files.by_id(p.file_id)
            return st.st_ctime_ns == row.ctime_ns or p.fingerprint is None \
                or content.fingerprint(original) == p.fingerprint
        except OSError:
            return False

    # -- cleanup ---------------------------------------------------------------------------------

    def cleanup(self, job: Job, args: Sequence[str]) -> str:
        patterns = cleanup_patterns(args, self.env)
        root = self.cfg.as_of(job.hopper).unprocessed_dir
        trashed: List[Tuple[Pass, str]] = []             # what was deleted, and the glob
        finished_gone: List[Tuple[Pass, str]] = []       # inputs whose finished file in the clash folder was
        try:
            for p in self.db.passes.for_job(job.id):
                finished = None if p.made else finished_file(p)
                if finished:
                    pattern = matching(in_folder(finished), patterns)
                    if pattern and _unlink(root / finished):
                        finished_gone.append((p, pattern))
                if p.outcome != Outcome.UNPROCESSED or not p.current_path:
                    continue
                inside = in_folder(p.current_path)
                if patterns is DEFAULT_PATTERNS and inside.startswith(f"{REVERTED}/"):
                    continue
                pattern = matching(inside, patterns)
                if pattern and _unlink(root / p.current_path):
                    trashed.append((p, pattern))
        finally:
            with self.db.transaction():
                for p, pattern in finished_gone:
                    note = f"its finished file was deleted by cleanup ({pattern})"
                    self.db.passes.moved(p.id, p.outcome, p.current_path, "; ".join(filter(None, (p.fate_note, note))))
                for p, pattern in trashed:
                    self.db.passes.moved(p.id, Outcome.TRASHED, p.current_path, f"deleted by cleanup ({pattern})")
                message = f"deleted {len(trashed)} leftovers"
                if finished_gone:
                    message += f" and {len(finished_gone)} finished files"
                if trashed or finished_gone:
                    self.db.history.add("trashed", job.name, f"cleanup {message}")
        return message


def cleanup_patterns(args: Sequence[str], env: Mapping[str, str]) -> Tuple[str, ...]:
    """What a cleanup step throws away."""
    return tuple(args) or tuple(env.get("CLEANUP_PATTERNS", "").split()) or DEFAULT_PATTERNS


def _unlink(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
