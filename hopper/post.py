"""Post: what postprocess scripts are given, and what hopper notes after each one.

Every postprocess script is run as::

    script UNPROCESSED PROCESSED CHANGES [its own arguments]

- UNPROCESSED: the job's folder in unprocessed_dir (_unprocessed/job-0017).
  It may not exist: a job that left nothing behind has none.
- PROCESSED: the pipeline's processed_dir, the library.
- CHANGES: a file with one line per file the job handled, three fields
  separated by tabs::

      status    from                        to
      processed Some.Movie.2020/movie.mkv   Some Movie (2020)/Some Movie (2020).mkv

  from is the path in the watch folder, to the path in PROCESSED or
  UNPROCESSED (whichever its status names). Statuses: processed,
  duplicate, unprocessed, consumed, trashed, lost, retried, and for files
  the script made rather than received: extra, extra-duplicate,
  extra-unprocessed (its name was taken: kept in UNPROCESSED/_extras/) and
  extra-trashed.
  A field with nothing to say (the from of an extra, the to of a consumed
  file) is a single ``-``, so ``while IFS=$'\\t' read -r status from to``
  works (bash merges empty tab-separated fields). A backslash, tab or
  newline in a name is written \\\\, \\t, \\n.

A postprocess script may delete files from UNPROCESSED (that's how a
cleanup script throws away samples and .nfo files) and nothing else. After
each one, hopper notes which of the job's leftovers are gone (``trashed``),
rewrites the folder's why.txt and the CHANGES file for the next script, and
removes the folder if nothing is left in it.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Tuple

from . import fsops
from .config import Pipeline, Settings
from .db import Database
from .model import Job, Outcome
from .publisher import count_outcomes, escape, write_why

NOTHING = "-"          # an empty field, written so `read` doesn't merge it away
EXTRA_STATUS = {Outcome.PROCESSED: "extra", Outcome.DUPLICATE: "extra-duplicate",
                Outcome.UNPROCESSED: "extra-unprocessed", Outcome.TRASHED: "extra-trashed"}


class Post:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    def changes_path(self, job: Job) -> Path:
        return self.settings.data_dir / "changes" / f"{job.name}.tsv"

    def unprocessed_folder(self, job: Job, p: Pipeline) -> Path:
        for jf in self.db.job_files.for_job(job.id):
            if jf.outcome in (Outcome.UNPROCESSED, Outcome.TRASHED) and jf.final_path:
                return p.unprocessed_dir / jf.final_path.split("/", 1)[0]
        return p.unprocessed_dir / job.name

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

    def arguments(self, job: Job, p: Pipeline) -> List[str]:
        return [str(self.unprocessed_folder(job, p)), str(p.processed_dir),
                str(self.write_changes(job))]

    def after(self, job: Job, p: Pipeline, script: str) -> int:
        """Note the leftovers a postprocess script deleted. Returns how many."""
        folder = self.unprocessed_folder(job, p)
        trashed = 0
        for jf in self.db.job_files.for_job(job.id):
            if jf.outcome != Outcome.UNPROCESSED or not jf.final_path:
                continue
            if not os.path.lexists(p.unprocessed_dir / jf.final_path):
                self.db.job_files.decide(job.id, jf.path, Outcome.TRASHED, jf.final_path,
                                         f"deleted by {script} ({jf.reason})")
                trashed += 1
        for x in self.db.extras.for_job(job.id):
            if x.outcome == Outcome.UNPROCESSED and x.final_path and \
                    not os.path.lexists(p.unprocessed_dir / x.final_path):
                self.db.extras.add(job.id, x.path, Outcome.TRASHED,
                                   f"deleted by {script} ({x.reason})", x.final_path)
                trashed += 1
        if trashed:
            self.db.history.add("trashed", job.pipeline, job.name,
                                f"{script} deleted {trashed} leftovers")
            self.db.jobs.update(job.id, counts=count_outcomes(self.db, job.id))
        if folder.is_dir():
            write_why(folder, job, self.db)
            fsops.remove_empty_dirs(folder, keep_root=False)
        return trashed

