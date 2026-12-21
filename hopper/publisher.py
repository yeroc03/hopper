"""Publisher: once a job's script has finished, puts every file where it belongs.

For a job whose script succeeded (exit code 0):

- what the script put in output/ goes into the output folder under the same
  relative name, folders merging with what's already there. Nothing there is
  ever replaced: an identical file already in place makes the new one a
  duplicate (nothing to do); a different one is a clash, and the input goes
  to the unprocessed folder raw, with the reason. A file the script made (an
  extra) that clashes goes to the job's unprocessed folder under _extras/:
  it may be hours of work, like an encode;
- names already taken in the output folder are compared first, all of
  them, before anything is placed (``jobs.compare_taken``), so placing is a
  quick run of renames and a hopper reading the output folder sees the
  job's files arrive together, not spread over minutes of comparing;
- what the script left in the job folder outside output/ goes to
  <unprocessed>/movies-0017, raw, at its original path, with the reason the
  script gave in .reasons (or a plain "left in the job folder");
- an input whose copy is gone was consumed by the script.

For a job whose script failed (or timed out, or was stopped), nothing is
published: every input goes to <unprocessed>/movies-0017, raw.

"Raw" means as it arrived: the job's own copy if the script left it as it
was, else a fresh copy of the original from the input folder.

The leftovers gather in the job folder's .unprocessed/ first, and move to
the unprocessed folder with one rename, so a folder in unprocessed_dir is always
complete. Everything here can be run again after an interruption: each step
checks what's already done.

For a dry run, ``report`` works out the same answers without moving
anything, and writes them to a report.
"""
from __future__ import annotations

import csv
import os
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import fsops, jobs
from .config import Config
from .db import Database
from .model import FileState, Job, JobFile, Outcome, DryStatus
from .spec.contract import NONE

WHY = "why.txt"
WHY_SPARE = "why.hopper.txt"     # if an input is itself called why.txt
EXTRAS = "_extras"               # clashing files the script made, in the unprocessed folder


class Publisher:
    def __init__(self, db: Database, cfg: Config, beat: Optional[Callable[[], None]] = None):
        self.db = db
        self.cfg = cfg
        self.beat = beat            # the manager's heartbeat, kept going while comparing

    # -- real jobs ---------------------------------------------------------------------------

    def finish(self, job: Job) -> Dict[str, int]:
        """Publish a finished job (or put everything back raw, if it failed). Returns counts."""
        folder = jobs.Folder(Path(job.folder)) if job.folder else jobs.Folder(
            self.cfg.workspace_dir / job.name)
        t = jobs.trace(folder) if folder.root.exists() else jobs.Trace()
        script = job.process_script or "the process script"
        failure = None if job.ok else (job.reason or f"{script} failed")
        reasons = folder.read_reasons() if folder.root.exists() else {}
        compared = {} if failure else self._compare_first(job, t, folder)
        names = fsops.CaseIndex()

        # Decide every input, and note where each one to be placed is going, before
        # anything moves: if the container stops mid-move, the next attempt can tell
        # whether a move happened (_already_placed). One transaction, one commit.
        to_place: List[Tuple[JobFile, str]] = []
        with self.db.transaction():
            for jf in self.db.job_files.for_job(job.id):
                if jf.outcome is not None:
                    continue
                if jf.final_path is not None and self._already_placed(jf):
                    self.db.job_files.decide(job.id, jf.path, Outcome.PROCESSED, jf.final_path)
                    continue
                if failure:
                    self._unprocessed(job, jf, failure)
                    continue
                kind, where = jobs.classify((jf.staged_inode, jf.staged_gen), t)
                if kind == jobs.PROCESSED:
                    self.db.job_files.decide(job.id, jf.path, None, final_path=where)
                    to_place.append((jf, where))
                elif kind == jobs.LEFTOVER:
                    self._unprocessed(job, jf, leftover_reason(job, jf.path, where, reasons))
                else:
                    self.db.job_files.decide(job.id, jf.path, Outcome.CONSUMED,
                                             reason=f"removed by {script}")

        # The moves themselves: a quick run of links and renames (compared first).
        placed = [(jf, where, *jobs.place(folder.output / where, self.cfg.output_dir, where,
                                          compared, names))
                  for jf, where in to_place]
        with self.db.transaction():
            for jf, where, result, why in placed:
                if result == jobs.PLACED:
                    self.db.job_files.decide(job.id, jf.path, Outcome.PROCESSED, where)
                elif result == jobs.DUPLICATE:
                    self.db.job_files.decide(job.id, jf.path, Outcome.DUPLICATE, where,
                                             "an identical file is already in the library")
                else:
                    self._unprocessed(job, jf, f"already in the library as {where} ({why})")

        if not failure:
            self._place_extras(job, t, folder, compared, names)
        self._gather_unprocessed(job, folder, t)

        with self.db.transaction():
            self.db.execute("UPDATE files SET state = ? WHERE job_id = ? AND state = ?",
                            (FileState.HANDLED, job.id, FileState.IN_JOB))
            counts = count_outcomes(self.db, job.id)
            self.db.jobs.update(job.id, counts=counts, folder=None)
        folder.remove()
        return counts

    def _already_placed(self, jf: JobFile) -> bool:
        here = jobs.identity(self.cfg.output_dir / jf.final_path)
        return jobs.same_identity(here, (jf.staged_inode, jf.staged_gen))

    def _compare_first(self, job: Job, t: jobs.Trace, folder: jobs.Folder) -> jobs.Compared:
        """Compare every file this job will place whose name is already taken."""
        rows = self.db.job_files.for_job(job.id)
        rels = [where for jf in rows if jf.outcome is None
                for kind, where in [jobs.classify((jf.staged_inode, jf.staged_gen), t)]
                if kind == jobs.PROCESSED]
        rels += jobs.extras([(jf.staged_inode, jf.staged_gen) for jf in rows], t)
        return jobs.compare_taken(folder.output, self.cfg.output_dir, rels, beat=self.beat)

    def _unprocessed(self, job: Job, jf: JobFile, reason: str) -> None:
        # final_path is filled in once the job's unprocessed folder exists
        self.db.job_files.decide(job.id, jf.path, Outcome.UNPROCESSED, None, reason)

    def _place_extras(self, job: Job, t: jobs.Trace, folder: jobs.Folder,
                      compared: jobs.Compared, names: fsops.CaseIndex) -> None:
        staged = [(jf.staged_inode, jf.staged_gen) for jf in self.db.job_files.for_job(job.id)]
        made = jobs.extras(staged, t)
        if not made:
            return
        # Noted first, with their identities: placing keeps the inode, so revert can tell
        # later that the file in the output folder is still this one.
        with self.db.transaction():
            for rel in made:
                self.db.extras.add(job.id, rel, Outcome.PROCESSED, final_path=rel)
                self.db.extras.identify(job.id, rel, *jobs.identity(folder.output / rel))
        results = []
        for rel in made:
            result, why = jobs.place(folder.output / rel, self.cfg.output_dir, rel, compared, names)
            if result == jobs.CLASH:            # kept: it may be hours of work, like an encode
                dst = folder.building / EXTRAS / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.rename(folder.output / rel, dst)
            results.append((rel, result, why))
        with self.db.transaction():
            for rel, result, why in results:
                if result == jobs.DUPLICATE:
                    self.db.extras.add(job.id, rel, Outcome.DUPLICATE,
                                       "an identical file is already in the library", rel)
                elif result == jobs.CLASH:
                    self.db.extras.add(job.id, rel, Outcome.UNPROCESSED,
                                       f"made by {job.process_script}, not placed as {rel} ({why})")

    def _gather_unprocessed(self, job: Job, folder: jobs.Folder, t: jobs.Trace) -> None:
        leftovers = [jf for jf in self.db.job_files.for_job(job.id)
                     if jf.outcome == Outcome.UNPROCESSED]
        made = [x for x in self.db.extras.for_job(job.id) if x.outcome == Outcome.UNPROCESSED]
        if not leftovers and not made:
            return
        named = [r.final_path for r in leftovers + made if r.final_path]
        if named and not folder.building.exists():
            return                                   # moved into place before an interruption
        target = (self.cfg.unprocessed_dir / named[0].split("/", 1)[0] if named
                  else fsops.unique_path(self.cfg.unprocessed_dir / job.name))
        source = Path(job.source) if job.source else self.cfg.input_dir
        for jf in leftovers:
            dst = folder.building / jf.path
            if os.path.lexists(dst):
                continue                             # gathered before an interruption
            src, how = jobs.raw_source((jf.staged_inode, jf.staged_gen), jf.size, jf.mtime_ns, t,
                                       folder, source / jf.path, jf.inode, include_output=True)
            if src is None:
                self.db.job_files.decide(job.id, jf.path, Outcome.LOST, None,
                                         f"{jf.reason}; {how}")
                continue
            jobs.take(src, how, dst, self.cfg.staging)
            if how == jobs.CHANGED_COPY:
                self.db.job_files.decide(job.id, jf.path, Outcome.UNPROCESSED, None,
                                         f"{jf.reason}; the original has left the input "
                                         "folder, so this is the script's changed copy")
        kept = [jf for jf in self.db.job_files.for_job(job.id) if jf.outcome == Outcome.UNPROCESSED]
        if not kept and not made:
            fsops.remove_tree(folder.building)
            return
        with self.db.transaction():
            for jf in kept:
                self.db.job_files.decide(job.id, jf.path, Outcome.UNPROCESSED,
                                         f"{target.name}/{jf.path}", jf.reason)
            for x in made:
                self.db.extras.add(job.id, x.path, Outcome.UNPROCESSED, x.reason,
                                   f"{target.name}/{EXTRAS}/{x.path}")
        write_why(folder.building, job, self.db)
        self.cfg.unprocessed_dir.mkdir(parents=True, exist_ok=True)
        os.rename(folder.building, target)
        self.db.history.add("unprocessed", job.name,
                            f"{len(kept) + len(made)} files in {target}")

    # -- dry runs ----------------------------------------------------------------------------

    def report(self, job: Job) -> Path:
        """Work out what a dry run's job would have done, and write it down."""
        folder = jobs.Folder(Path(job.folder)) if job.folder else jobs.Folder(
            self.cfg.workspace_dir / job.name)
        t = jobs.trace(folder) if folder.root.exists() else jobs.Trace()
        source = Path(job.source) if job.source else self.cfg.input_dir
        script = job.process_script or "the process script"
        failure = None if job.ok else (job.reason or f"{script} failed")
        reasons = folder.read_reasons() if folder.root.exists() else {}
        rows: List[List[str]] = []
        names = fsops.CaseIndex()
        decided: List[Tuple[str, str, Optional[str], Optional[str]]] = []

        for jf in self.db.job_files.for_job(job.id):
            if jf.outcome == Outcome.LOST:
                rows.append([Outcome.LOST, jf.path, "", jf.reason or ""])
                continue
            if failure:
                status, where, note = DryStatus.UNPROCESSED, jf.path, failure
            else:
                kind, where = jobs.classify((jf.staged_inode, jf.staged_gen), t)
                note = ""
                if kind == jobs.PROCESSED:
                    result, why = jobs.preview(folder.output / where, self.cfg.output_dir, where,
                                               itself=source / jf.path, names=names)
                    status = {jobs.PLACED: DryStatus.PROCESS, jobs.DUPLICATE: DryStatus.DUPLICATE,
                              jobs.UNCHANGED: DryStatus.UNCHANGED, jobs.CLASH: DryStatus.CLASH}[result]
                    note = why or ""
                elif kind == jobs.LEFTOVER:
                    note = leftover_reason(job, jf.path, where, reasons)
                    status, where = DryStatus.UNPROCESSED, jf.path
                else:
                    status, where, note = DryStatus.CONSUMED, "", f"removed by {script}"
            decided.append((jf.path, status, where or None, note or None))
            rows.append([status, jf.path, where or "", note])

        made: List[Tuple[str, str, Optional[str]]] = []
        if not failure:
            staged = [(jf.staged_inode, jf.staged_gen) for jf in self.db.job_files.for_job(job.id)]
            for rel in jobs.extras(staged, t):
                result, why = jobs.preview(folder.output / rel, self.cfg.output_dir, rel,
                                           names=names)
                status = {jobs.PLACED: DryStatus.EXTRA, jobs.DUPLICATE: DryStatus.DUPLICATE,
                          jobs.UNCHANGED: DryStatus.UNCHANGED, jobs.CLASH: DryStatus.CLASH}[result]
                made.append((rel, status, why))
                rows.append([status, "", rel, why or "made by " + script])
        with self.db.transaction():
            for path, status, where, note in decided:
                self.db.job_files.decide(job.id, path, status, where, note)
            for rel, status, why in made:
                self.db.extras.add(job.id, rel, status, why, rel)

        path = self.cfg.reports_dir / f"{job.name}.tsv"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", newline="") as fh:
            out = csv.writer(fh, delimiter="\t", lineterminator="\n")
            out.writerow(["status", "from", "to", "note"])
            for row in rows:
                out.writerow([jobs.escape(v) for v in row])
        os.replace(tmp, path)
        with self.db.transaction():
            counts = dict(Counter(r[0] for r in rows))
            self.db.jobs.update(job.id, counts=counts, report=str(path), folder=None)
        folder.remove()
        return path


def leftover_reason(job: Job, path: str, where: str, reasons: Dict[str, str]) -> str:
    """Why an input is a leftover: what the script said in .reasons, else where it was left."""
    script = job.process_script or "the process script"
    if script == NONE:
        return "not processed: HOPPER_PROCESS is none"
    why = reasons.get(path)
    if why:
        return f"{script}: {why}"
    place = "" if where.startswith(jobs.INPUT + "/") else f" (as {where})"
    return f"left in the job folder by {script}{place}"


def count_outcomes(db: Database, job_id: int) -> Dict[str, int]:
    """How many of a job's files ended up where: {"processed": 3, "unprocessed": 1, ...}."""
    c = Counter(jf.outcome for jf in db.job_files.for_job(job_id) if jf.outcome)
    for x in db.extras.for_job(job_id):
        c["extra " + x.outcome] += 1
    return dict(c)


def why_lines(job: Job, files: List[Tuple[str, str]]) -> List[str]:
    if job.process_script == NONE:
        ran = "HOPPER_PROCESS is none: nothing was processed"
    elif job.exit_code is not None:
        ran = f"{job.script_label} exited with {job.exit_code}"
    else:
        ran = job.reason or "the process script didn't run"
    lines = [f"hopper {job.name}", ran,
             "", "Why each file is here:"]
    width = min(60, max((len(path) for path, _ in files), default=0))
    for path, reason in files:
        lines.append(f"  {path:<{width}}  {reason}")
    return lines


def write_why(folder: Path, job: Job, db: Database) -> Optional[Path]:
    """Write (or rewrite, or remove) the note in a job's unprocessed folder."""
    files = [(jf.path, jf.reason or "") for jf in db.job_files.for_job(job.id)
             if jf.outcome == Outcome.UNPROCESSED]
    files += [(f"{EXTRAS}/{x.path}", x.reason or "") for x in db.extras.for_job(job.id)
              if x.outcome == Outcome.UNPROCESSED]
    taken = {jf.path for jf in db.job_files.for_job(job.id)}
    path = folder / (WHY_SPARE if WHY in taken else WHY)
    if not files:
        path.unlink(missing_ok=True)
        return None
    if folder.is_dir():
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("\n".join(why_lines(job, files)) + "\n")
        os.replace(tmp, path)
    return path
