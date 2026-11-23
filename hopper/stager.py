"""Stager: fills a new job folder with copies of the job's files.

For a real job the files come from the watch folder; for a dry run, from
whatever folder the dry run reads. Either way the originals are only read.

Before copying a file the stager checks it's still the file the job was
given (same inode). One that changed or left since the last scan is taken
out of the job and left to the next scan.

After an interruption (the container restarted mid-job) ``restage`` builds
the folder again: fresh copies of originals still in place, and the job's
own untouched copies of any that have since left the watch folder, so
nothing that existed only in the job folder is lost.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import fsops, jobs
from .config import Settings
from .db import Database
from .model import FileState, Job, Outcome
from .scripts import Script


class Stager:
    def __init__(self, db: Database, settings: Settings,
                 alert: Optional[Callable[[str, str, str], None]] = None):
        self.db = db
        self.settings = settings
        self.alert = alert or (lambda key, title, message: None)

    def folder_for(self, job: Job, scratch_dir: Path) -> jobs.Folder:
        """A new job folder. A folder left over under the same name (from a database that
        was reset, say) is left alone, and this job gets job-0017-2."""
        return jobs.Folder(fsops.unique_path(scratch_dir / job.name))

    def stage(self, job: Job, folder: jobs.Folder, source: Path, script: Script,
              pipeline_files: bool) -> Tuple[int, int]:
        """Copy the job's files into folder/input. Returns (files staged, real copies made).

        pipeline_files: the files come from the pipeline's watch folder and are
        tracked in the files table (a real job), rather than a dry run's source.
        """
        folder.create()
        jobs.copy_script(script.path, folder)
        staged = copies = 0
        for jf in self.db.job_files.for_job(job.id):
            original = source / jf.path
            try:
                st = original.lstat()
            except OSError:
                st = None
            if st is None or st.st_ino != jf.inode:
                self._drop(job, jf.path, gone=st is None, pipeline_files=pipeline_files)
                continue
            try:
                inode, was_copy = fsops.stage(original, folder.input / jf.path,
                                              self.settings.staging)
            except fsops.StagingError:
                raise
            except OSError as exc:      # anything else: say which file
                raise fsops.StagingError(f"can't copy {original}: {exc.strerror}") from exc
            gen = fsops.generation(folder.input / jf.path)
            self.db.job_files.staged(job.id, jf.path, inode, gen)
            staged += 1
            copies += was_copy
        if copies:
            self.alert(f"copies:{job.pipeline}", f"{job.pipeline}: real copies, not reflinks",
                       f"{job.name}: {copies} files were copied in full because "
                       f"{folder.root.parent} can't make reflinks. That costs space and time.")
        return staged, copies

    def _drop(self, job: Job, path: str, gone: bool, pipeline_files: bool) -> None:
        self.db.job_files.remove(job.id, path)
        if pipeline_files:
            row = self.db.files.get(job.pipeline, path)
            if row and row.job_id == job.id:
                if gone:
                    self.db.files.gone(row.id)
                else:
                    self.db.files.set_state([row.id], FileState.WAITING)
        self.db.history.add("left the job", job.pipeline, job.name,
                            f"{path}: {'gone' if gone else 'changed'} before it was copied")

    def restage(self, job: Job, folder: jobs.Folder, source: Path, script: Script,
                pipeline_files: bool) -> Tuple[int, int]:
        """Build an interrupted job's folder again, keeping copies whose originals have left."""
        old = None
        if folder.root.exists():
            old = jobs.Folder(fsops.unique_path(folder.root.with_name(folder.root.name + ".old")))
            os.rename(folder.root, old.root)
        t = jobs.trace(old) if old else jobs.Trace()
        script_path = script.path
        if old and fsops.inside(script_path, folder.root):       # the job's own copy
            script_path = old.root / script_path.relative_to(folder.root)
        try:
            folder.create()
            jobs.copy_script(script_path, folder)
            staged = copies = 0
            before = self.db.job_files.for_job(job.id)
            self.db.job_files.clear_outcomes(job.id)    # also forgets the old staged inodes
            for jf in before:
                if jf.outcome == Outcome.LOST:
                    continue
                original = source / jf.path
                dst = folder.input / jf.path
                staged_before = (jf.staged_inode, jf.staged_gen) if old else (None, None)
                src, how = jobs.raw_source(staged_before, jf.size, jf.mtime_ns,
                                           t, old or folder, original, jf.inode,
                                           include_output=True)
                if src is None:
                    self.db.job_files.decide(job.id, jf.path, Outcome.LOST,
                                             reason="interrupted, and " + how)
                    continue
                copies += jobs.take(src, how, dst, self.settings.staging)
                if how == jobs.CHANGED_COPY:
                    self.db.history.add("restaged a changed copy", job.pipeline, job.name,
                                        f"{jf.path}: the original has left the watch folder")
                self.db.job_files.staged(job.id, jf.path, *jobs.identity(dst))
                staged += 1
        finally:
            if old:
                old.remove()
        return staged, copies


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
