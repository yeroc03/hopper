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
  duplicate, unprocessed, consumed, trashed, lost, retried, and for files
  the script made rather than received: extra, extra-duplicate,
  extra-unprocessed (its name was taken: kept in UNPROCESSED/_extras/) and
  extra-trashed.
  A field with nothing to say (the from of an extra, the to of a consumed
  file) is a single ``-``, so ``while IFS=$'\\t' read -r status from to``
  works (bash merges empty tab-separated fields). A backslash, tab or
  newline in a name is written \\\\, \\t, \\n.

Deleting is hopper's job: the built-in ``cleanup`` throws away junk
leftovers, and the built-in ``delete`` removes originals from the input
folder (see ``hopper.builtins``). If a script does delete a leftover anyway,
hopper notices after it ends: the leftover is noted as ``trashed``, why.txt
and the CHANGES file are rewritten for the next step, and the folder is
removed once nothing is left in it.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Tuple

from . import fsops
from .config import Config
from .db import Database
from .model import Job, Outcome
from .jobs import escape
from .publisher import count_outcomes, write_why

NOTHING = "-"          # an empty field, written so `read` doesn't merge it away
EXTRA_STATUS = {Outcome.PROCESSED: "extra", Outcome.DUPLICATE: "extra-duplicate",
                Outcome.UNPROCESSED: "extra-unprocessed", Outcome.TRASHED: "extra-trashed"}


class Post:
    def __init__(self, db: Database, cfg: Config):
        self.db = db
        self.cfg = cfg

    def changes_path(self, job: Job) -> Path:
        return self.cfg.changes_dir / f"{job.name}.tsv"

    def unprocessed_folder(self, job: Job) -> Path:
        return self.recorded_folder(job) or self.cfg.unprocessed_dir / job.name

    def recorded_folder(self, job: Job) -> Optional[Path]:
        """The job's folder in the unprocessed folder, as its records name it (None if no
        file of the job has ever been there)."""
        here = (Outcome.UNPROCESSED, Outcome.TRASHED, Outcome.REVERTING)
        rows = [r for r in self.db.job_files.for_job(job.id) if r.outcome in here] + \
               [x for x in self.db.extras.for_job(job.id) if x.outcome in here]
        for r in rows:
            if r.final_path:
                return self.cfg.unprocessed_dir / r.final_path.split("/", 1)[0]
        return None

    def lines(self, job: Job) -> List[Tuple[str, str, str]]:
        rows = []
        for jf in self.db.job_files.for_job(job.id):
            to = ""
            if jf.outcome in (Outcome.PROCESSED, Outcome.DUPLICATE):
                to = jf.final_path or ""
            elif jf.outcome == Outcome.UNPROCESSED and jf.final_path:
                to = jf.final_path.split("/", 1)[1]        # inside the job's own folder
            rows.append((jf.outcome or "unknown", jf.path, to or NOTHING))
        for x in self.db.extras.for_job(job.id):
            to = x.path
            if x.outcome == Outcome.UNPROCESSED and x.final_path:
                to = x.final_path.split("/", 1)[1]          # _extras/... in the job's folder
            elif x.outcome == Outcome.TRASHED:
                to = NOTHING
            rows.append((EXTRA_STATUS.get(x.outcome, x.outcome), NOTHING, to))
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
        return [str(self.unprocessed_folder(job)), str(self.cfg.output_dir),
                str(self.write_changes(job))]

    def after(self, job: Job, script: str) -> int:
        """Note the leftovers a postprocess step deleted. Returns how many."""
        folder = self.unprocessed_folder(job)
        trashed = 0
        with self.db.transaction():
            for jf in self.db.job_files.for_job(job.id):
                if jf.outcome != Outcome.UNPROCESSED or not jf.final_path:
                    continue
                if not os.path.lexists(self.cfg.unprocessed_dir / jf.final_path):
                    self.db.job_files.decide(job.id, jf.path, Outcome.TRASHED, jf.final_path,
                                             f"deleted by {script} ({jf.reason})")
                    trashed += 1
            for x in self.db.extras.for_job(job.id):
                if x.outcome == Outcome.UNPROCESSED and x.final_path and \
                        not os.path.lexists(self.cfg.unprocessed_dir / x.final_path):
                    self.db.extras.add(job.id, x.path, Outcome.TRASHED,
                                       f"deleted by {script} ({x.reason})", x.final_path)
                    trashed += 1
            if trashed:
                self.db.history.add("trashed", job.name,
                                    f"{script} deleted {trashed} leftovers")
                self.db.jobs.update(job.id, counts=count_outcomes(self.db, job.id))
        if folder.is_dir():
            write_why(folder, job, self.db)
            fsops.remove_empty_dirs(folder, keep_root=False)
        return trashed

