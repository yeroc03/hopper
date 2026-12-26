"""Post: what postprocess scripts are given, and what hopper notes after each one.

Every postprocess script is run as::

    script UNPROCESSED PROCESSED CHANGES [its own arguments]

- UNPROCESSED: the job's folder in the unprocessed folder (_unprocessed/movies-0017).
  It may not exist: a job that left nothing behind has none.
- PROCESSED: the hopper's output folder, the library.
- CHANGES: a file with one line per file the job handled, three fields
  separated by tabs::

      status    from                        to
      processed Some.Movie.2020/movie.mkv   Some Movie (2020)/Some Movie (2020).mkv

  from is the path in the input folder, to the path in PROCESSED or
  UNPROCESSED (whichever its status names). Statuses: processed,
  duplicate, unprocessed, consumed, trashed, cleared, lost, retried, and for
  files the script made rather than received: extra, extra-duplicate,
  extra-unprocessed (its name was taken: kept in UNPROCESSED/.clash/),
  extra-trashed and extra-cleared.
  A field with nothing to say (the from of an extra, the to of a consumed
  file) is a single ``-``, so ``while IFS=$'\\t' read -r status from to``
  works (bash merges empty tab-separated fields). A backslash, tab or
  newline in a name is written \\\\, \\t, \\n.

A script of yours changes no files: it reads the two folders and CHANGES, and tells
something else about them. What changes files after a job is one of hopper's own
steps, so that hopper knows about it (``hopper.builtins``): ``cleanup`` throws away
leftovers, ``delete`` removes originals from the input folder, ``clash`` places a file
whose name was taken. If a script does delete a leftover anyway, hopper notices after
it ends: the leftover is noted as ``trashed`` (one it moved or renamed looks the same, and
one it edited isn't noticed), why.txt and the CHANGES file are rewritten for the next
step, and the folder is removed once nothing is left in it.

You, the person, can sort the unprocessed folder by hand: move a leftover where
it belongs (or delete it, or have another hopper watch that folder), and
within a few minutes hopper notices it has gone (``Post.cleared``, from the manager's turn) and notes it ``cleared``.
Then it no longer counts as waiting for you, why.txt is rewritten, and a job
folder you've emptied is removed.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import fsops
from .config import Config
from .db import Database
from .model import Job, Outcome, Pass
from .jobs import escape
from .publisher import write_why

NOTHING = "-"          # an empty field, written so `read` doesn't merge it away
EXTRA_STATUS = {Outcome.PROCESSED: "extra", Outcome.DUPLICATE: "extra-duplicate",
                Outcome.UNPROCESSED: "extra-unprocessed", Outcome.TRASHED: "extra-trashed",
                Outcome.CLEARED: "extra-cleared"}


CLEARED_NOTE = "no longer in the unprocessed folder: moved, deleted, or taken by the next hopper"


class Post:
    def __init__(self, db: Database, cfg: Config):
        self.db = db
        self.cfg = cfg

    def changes_path(self, job: Job) -> Path:
        return self.cfg.changes_dir / f"{job.name}.tsv"

    def root(self, job: Job) -> Path:
        """The unprocessed folder as it was when the job ran."""
        return self.cfg.as_of(job.hopper).unprocessed_dir

    def unprocessed_folder(self, job: Job) -> Path:
        return self.recorded_folder(job) or self.root(job) / job.name

    def recorded_folder(self, job: Job) -> Optional[Path]:
        """The job's folder in the unprocessed folder, as its records name it (None if no
        file of the job has ever been there)."""
        here = (Outcome.UNPROCESSED, Outcome.TRASHED, Outcome.CLEARED, Outcome.REVERTING)
        for p in self.db.passes.for_job(job.id):
            if p.outcome in here and p.current_path:
                return self.root(job) / p.current_path.split("/", 1)[0]
        return None

    def lines(self, job: Job) -> List[Tuple[str, str, str]]:
        """The job's files as CHANGES has them: status, from, to."""
        rows = []
        for p in self.db.passes.for_job(job.id):
            to = ""
            if p.outcome in (Outcome.PROCESSED, Outcome.DUPLICATE):
                to = p.current_path or ""
            elif p.outcome == Outcome.UNPROCESSED and p.current_path:
                to = p.current_path.split("/", 1)[1]        # inside the job's own folder
            status = EXTRA_STATUS.get(p.outcome, p.outcome) if p.made else p.outcome
            rows.append((status or "unknown", NOTHING if p.made else p.path, to or NOTHING))
        return rows

    def write_changes(self, job: Job) -> Path:
        path = self.changes_path(job)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w") as fh:
            for row in self.lines(job):
                fh.write("\t".join(escape(v) for v in row) + "\n")
        os.replace(tmp, path)
        return path

    def arguments(self, job: Job) -> List[str]:
        return [str(self.unprocessed_folder(job)), str(self.cfg.as_of(job.hopper).output_dir),
                str(self.write_changes(job))]

    def after(self, job: Job, script: str) -> int:
        """Note the leftovers a postprocess step deleted. Returns how many."""
        folder, root = self.unprocessed_folder(job), self.root(job)
        gone = [p for p in self.db.passes.for_job(job.id) if p.outcome == Outcome.UNPROCESSED
                and p.current_path and not os.path.lexists(root / p.current_path)]
        if gone:
            with self.db.transaction():
                for p in gone:
                    self.db.passes.moved(p.id, Outcome.TRASHED, p.current_path, f"deleted by {script}")
                self.db.history.add("trashed", job.name, f"{script} deleted {len(gone)} leftovers")
        self._tidy(folder, job)
        return len(gone)

    def cleared(self) -> int:
        """Note the leftovers that have left the unprocessed folder since they were put
        there: sorted by hand, moved or deleted, or taken by the next hopper. Returns how many.

        Only finished jobs' leftovers are looked at (a running job is still deciding), and
        none while the unprocessed folder itself isn't there: a share that isn't mounted
        would look like every file gone."""
        waiting: Dict[int, List[Pass]] = {}
        for p in self.db.passes.waiting():
            waiting.setdefault(p.job_id, []).append(p)
        gone: List[Tuple[Job, List[Pass]]] = []
        for job_id, passes in waiting.items():
            job = self.db.jobs.get(job_id)
            root = self.root(job)
            missing = [p for p in passes if not os.path.lexists(root / p.current_path)]
            if missing and root.is_dir():
                gone.append((job, missing))
        if not gone:
            return 0
        with self.db.transaction():
            for job, passes in gone:
                n, where = len(passes), self.unprocessed_folder(job)
                for p in passes:
                    self.db.passes.moved(p.id, Outcome.CLEARED, p.current_path, CLEARED_NOTE)
                self.db.history.add("cleared", job.name,
                                    f"{n} {'file' if n == 1 else 'files'} no longer in {where}")
        for job, _passes in gone:
            self._tidy(self.unprocessed_folder(job), job)
        return sum(len(passes) for _job, passes in gone)

    def _tidy(self, folder: Path, job: Job) -> None:
        """Rewrite the job's why.txt for what's left in its folder (removing it when nothing
        is), and remove the folders left empty."""
        if folder.is_dir():
            write_why(folder, job, self.db)
            fsops.remove_empty_dirs(folder, keep_root=False)
