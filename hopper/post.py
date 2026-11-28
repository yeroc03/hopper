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
  extra-unprocessed (its name was taken: kept in UNPROCESSED/_extras/),
  extra-trashed and extra-cleared.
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

The unprocessed folder is yours to sort by hand, too: move a leftover where
it belongs (or delete it), and within a few minutes hopper notices it has
gone (``Post.cleared``, from the manager's turn) and notes it ``cleared``.
Then it no longer counts as waiting for you, why.txt is rewritten, and a job
folder you've emptied is removed.
"""
from __future__ import annotations

import os
from collections import Counter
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
                Outcome.UNPROCESSED: "extra-unprocessed", Outcome.TRASHED: "extra-trashed",
                Outcome.CLEARED: "extra-cleared"}


CLEARED_REASON = "no longer in the unprocessed folder: taken out by hand (moved or deleted)"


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
        here = (Outcome.UNPROCESSED, Outcome.TRASHED, Outcome.CLEARED, Outcome.REVERTING)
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
            elif x.outcome in (Outcome.TRASHED, Outcome.CLEARED):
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
        self._tidy(folder, job)
        return trashed

    def cleared(self) -> int:
        """Note the leftovers that have left the unprocessed folder since they were put
        there: sorted by hand, moved or deleted. Returns how many.

        Only finished jobs' leftovers are looked at (a running job is still deciding), and
        none while the unprocessed folder itself isn't there: a share that isn't mounted
        would look like every file gone."""
        root = self.cfg.unprocessed_dir
        if not root.is_dir():
            return 0
        inputs = [jf for jf in self.db.job_files.waiting()
                  if not os.path.lexists(root / jf.final_path)]
        made = [x for x in self.db.extras.waiting() if not os.path.lexists(root / x.final_path)]
        if not inputs and not made:
            return 0
        per_job = Counter(jf.job_id for jf in inputs) + Counter(x.job_id for x in made)
        jobs = {job_id: self.db.jobs.get(job_id) for job_id in per_job}
        with self.db.transaction():
            for jf in inputs:
                self.db.job_files.decide(jf.job_id, jf.path, Outcome.CLEARED, jf.final_path,
                                         CLEARED_REASON)
            for x in made:
                self.db.extras.add(x.job_id, x.path, Outcome.CLEARED, CLEARED_REASON,
                                   x.final_path)
            for job_id, n in per_job.items():
                where = self.unprocessed_folder(jobs[job_id])
                self.db.jobs.update(job_id, counts=count_outcomes(self.db, job_id))
                self.db.history.add("cleared", jobs[job_id].name,
                                    f"{n} {'file' if n == 1 else 'files'} no longer in {where}: "
                                    "taken out by hand")
        for job in jobs.values():
            self._tidy(self.unprocessed_folder(job), job)
        return len(inputs) + len(made)

    def _tidy(self, folder: Path, job: Job) -> None:
        """Rewrite the job's why.txt for what's left in its folder (removing it when nothing
        is), and remove the folders left empty."""
        if folder.is_dir():
            write_why(folder, job, self.db)
            fsops.remove_empty_dirs(folder, keep_root=False)

