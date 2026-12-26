"""Publisher: once a job's script has finished, puts every file where it belongs.

For a job whose script succeeded (exit code 0):

- what the script put in output/ goes into the output folder under the same
  relative name, folders merging with what's already there. Nothing there is
  ever replaced: an identical file already in place makes the new one a
  duplicate (nothing to do); a different one is a clash, and the file goes to
  the job's unprocessed folder under .clash/, by the name it wanted: it may be
  hours of work, like an encode;
- names already taken in the output folder are compared first, all of
  them, before anything is placed (``jobs.compare_taken``), so placing is a
  quick run of renames and a hopper reading the output folder sees the
  job's files arrive together, not spread over minutes of comparing. Files whose
  hashes are known needn't even be read;
- a placed file carries its hash, if it's known by then (``content``), for the
  next one that has its name, and for the next hopper;
- what the script left in the job folder outside output/ goes to
  <unprocessed>/movies-0017, raw, at its original path, with the reason the
  script gave in .reasons (or a plain "left in the job folder");
- an input whose copy is gone was consumed by the script.

For a job whose script failed (or timed out, or was stopped), nothing is
published: every input goes to <unprocessed>/movies-0017, raw.

"Raw" means as it arrived: the job's own copy if the script left it as it
was, else a fresh copy of the original from the input folder.

An input that clashes goes back raw like any other, so that retry has it: it's there
twice, as it arrived and, under .clash/, as the script finished it (one file with two
names, when the script only renamed it). The ``clash`` step places what's in .clash/,
``cleanup`` throws it away; without either it stays. The name is hidden so that a hopper
watching the unprocessed folder takes each file once.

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
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import content, fsops, jobs
from .config import Config
from .db import Database
from .model import Job, Outcome, DryStatus, Pass
from .spec.contract import NONE
from .spec.settings import NO_HASH

WHY = "why.txt"
WHY_SPARE = "why.hopper.txt"     # if an input is itself called why.txt
# In a job's unprocessed folder, beside the inputs as they arrived:
CLASHES = ".clash"               # finished files whose name was taken, by the name they wanted
REVERTED = ".revert"             # files the script made, that revert took back out of the output folder


class Publisher:
    def __init__(self, db: Database, cfg: Config, beat: Optional[Callable[[], None]] = None):
        self.db = db
        self.cfg = cfg
        self.beat = beat            # the manager's heartbeat, kept going while comparing

    # -- real jobs ---------------------------------------------------------------------------

    def finish(self, job: Job) -> Dict[str, int]:
        """Publish a finished job (or put everything back raw, if it failed). Returns counts."""
        cfg = self.cfg.as_of(job.hopper)
        folder = jobs.Folder(Path(job.folder)) if job.folder else jobs.Folder(cfg.workspace_dir / job.name)
        t = jobs.trace(folder) if folder.root.exists() else jobs.Trace()
        failure = None if job.ok else (job.reason or f"{job.script} failed")
        reasons = folder.read_reasons() if folder.root.exists() else {}
        made = [] if failure or self._was_gathering(job, folder) else \
            jobs.extras([p.copy for p in self.db.passes.taken(job.id)], t)
        compared = {} if failure else self._compare_first(cfg, job, made, t, folder)
        names = fsops.CaseIndex()

        # Decide every file, and note where each one to be placed is going, before
        # anything moves: if the container stops mid-move, the next attempt can tell
        # whether a move happened (_already_placed). One transaction, one commit.
        to_place: List[Tuple[Pass, str]] = []
        with self.db.transaction():
            for rel in made:                    # with their identities: placing keeps the inode
                self.db.passes.make(job.id, rel, *jobs.identity(folder.output / rel))
            for p in self.db.passes.for_job(job.id):
                if p.outcome is not None:
                    continue
                if p.wanted_path is not None and self._already_placed(cfg, p):
                    self.db.passes.decide(p.id, Outcome.PROCESSED, p.wanted_path)
                    continue
                if failure:
                    self._set_aside(job, p, failure)
                    continue
                if p.made:
                    if p.wanted_path in t.output:
                        to_place.append((p, p.wanted_path))
                    else:                       # set aside just before an interruption
                        self._clash(job, p, p.wanted_path, "its name was taken")
                    continue
                kind, where = jobs.classify(p.copy, t)
                if kind == jobs.PROCESSED:
                    self.db.passes.wants(p.id, where)
                    to_place.append((p, where))
                elif kind == jobs.LEFTOVER:
                    self._set_aside(job, p, leftover_reason(job, p.path, where, reasons))
                else:
                    self.db.passes.decide(p.id, Outcome.CONSUMED, note=f"removed by {job.script}")

        hashes = {p.id: self._hash_of(p, folder.output / where) for p, where in to_place}

        # The moves themselves: a quick run of links and renames (compared first).
        placed = []
        for p, where in to_place:
            result, why = jobs.place(folder.output / where, cfg.output_dir, where, compared, names)
            if result == jobs.CLASH and p.made:     # kept: it may be hours of work, like an encode
                dst = folder.building / CLASHES / where
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.rename(folder.output / where, dst)
            placed.append((p, where, result, why))
        with self.db.transaction():
            for p, where, result, why in placed:
                if result == jobs.PLACED:
                    self.db.passes.decide(p.id, Outcome.PROCESSED, where)
                    if hashes[p.id]:
                        self.db.passes.hashed(p.id, hashes[p.id])
                elif result == jobs.DUPLICATE:
                    self.db.passes.decide(p.id, Outcome.DUPLICATE, where,
                                          "an identical file is already in the library")
                else:
                    self._clash(job, p, where, why)

        self._gather_unprocessed(cfg, job, folder, t)

        with self.db.transaction():
            self.db.files.handled(job.id)
            self.db.jobs.update(job.id, folder=None)
        folder.remove()
        return self.db.passes.counts(job)

    def _was_gathering(self, job: Job, folder: jobs.Folder) -> bool:
        """Whether an earlier attempt was cut off while it gathered the leftovers, or just after.
        Everything was decided before that, and an input taken afresh is followed by its new copy
        since, so what the script made of it would look like a new file."""
        passes = self.db.passes.for_job(job.id)
        started = folder.building.exists() or any(p.outcome == Outcome.UNPROCESSED and p.current_path for p in passes)
        return started and all(p.outcome for p in passes)

    def _already_placed(self, cfg: Config, p: Pass) -> bool:
        return jobs.same_identity(jobs.identity(cfg.output_dir / p.wanted_path), p.copy)

    def _compare_first(self, cfg: Config, job: Job, made: List[str], t: jobs.Trace,
                       folder: jobs.Folder) -> jobs.Compared:
        """Compare every file this job will place whose name is already taken."""
        rels = [where for p in self.db.passes.taken(job.id) if p.outcome is None
                for kind, where in [jobs.classify(p.copy, t)] if kind == jobs.PROCESSED]
        return jobs.compare_taken(folder.output, cfg.output_dir, rels + made, beat=self.beat,
                                  keep=self.cfg.hash != NO_HASH)

    def _hash_of(self, p: Pass, path: Path) -> Optional[str]:
        """The hash of a file about to be placed, if it's known without reading it all, and the file
        carrying it: from staging, from being compared, or from its arrival if that was hashed
        while the processor ran and the processor left it as it was."""
        if self.cfg.hash == NO_HASH:
            return None
        found = content.known(path)
        if found is None and p.original_sha256 and not p.made and content.unchanged(
                path, p.size, p.mtime_ns, p.fingerprint):
            found = p.original_sha256
            content.mark(path, found, p.fingerprint)
        return found

    def _set_aside(self, job: Job, p: Pass, reason: str) -> None:
        # Where it is (current_path) is filled in once the job's unprocessed folder exists.
        self.db.passes.decide(p.id, Outcome.UNPROCESSED)
        self.db.passes.because(p.id, job.name, reason)

    def _clash(self, job: Job, p: Pass, where: str, why: str) -> None:
        self._set_aside(job, p, f"made by {job.script}, not placed as {where} ({why})" if p.made else
                        f"already in the library as {where} ({why})")

    def _gather_unprocessed(self, cfg: Config, job: Job, folder: jobs.Folder, t: jobs.Trace) -> None:
        leftovers = [p for p in self.db.passes.for_job(job.id) if p.outcome == Outcome.UNPROCESSED]
        if not leftovers:
            return
        named = [p.current_path for p in leftovers if p.current_path]
        if named and not folder.building.exists():
            return                                   # moved into place before an interruption
        target = (cfg.unprocessed_dir / named[0].split("/", 1)[0] if named
                  else fsops.unique_path(cfg.unprocessed_dir / job.name))
        for p in leftovers:                          # before the inputs are taken: it can be the same file
            finished = folder.output / p.wanted_path if p.wanted_path and not p.made else None
            if finished is not None and finished.is_file():
                kept_as = folder.building / CLASHES / p.wanted_path
                if not os.path.lexists(kept_as):
                    fsops.keep_twin(finished, kept_as)
        for p in leftovers:
            dst = folder.building / place_of(p)
            if os.path.lexists(dst):
                continue                             # gathered before an interruption (or made: put there)
            src, how = jobs.raw_source(p.copy, p.size, p.mtime_ns, t, folder, cfg.input_dir / p.path,
                                       p.original_inode, include_output=True)
            if src is None:
                self.db.passes.moved(p.id, Outcome.LOST, None, how)
                continue
            jobs.take(src, how, dst, cfg.staging)
            if how == jobs.FRESH:                    # another copy than the job's: this is the one to follow
                self.db.passes.staged(p.id, *jobs.identity(dst))
            elif how == jobs.CHANGED_COPY:
                self.db.passes.moved(p.id, Outcome.UNPROCESSED, None,
                                     "the original has left the input folder, so this is the script's changed copy")
        kept = [p for p in self.db.passes.for_job(job.id) if p.outcome == Outcome.UNPROCESSED]
        if not kept:
            fsops.remove_tree(folder.building)
            return
        with self.db.transaction():
            for p in kept:
                self.db.passes.moved(p.id, Outcome.UNPROCESSED, f"{target.name}/{place_of(p)}", p.fate_note)
        write_why(folder.building, job, self.db)
        cfg.unprocessed_dir.mkdir(parents=True, exist_ok=True)
        os.rename(folder.building, target)
        self.db.history.add("unprocessed", job.name, f"{len(kept)} files in {target}")

    # -- dry runs ----------------------------------------------------------------------------

    def report(self, job: Job) -> Path:
        """Work out what a dry run's job would have done, and write it down."""
        cfg = self.cfg.as_of(job.hopper)
        folder = jobs.Folder(Path(job.folder)) if job.folder else jobs.Folder(cfg.workspace_dir / job.name)
        t = jobs.trace(folder) if folder.root.exists() else jobs.Trace()
        source = Path(job.source) if job.source else cfg.input_dir
        failure = None if job.ok else (job.reason or f"{job.script} failed")
        reasons = folder.read_reasons() if folder.root.exists() else {}
        rows: List[List[str]] = []
        names = fsops.CaseIndex()
        taken = self.db.passes.taken(job.id)
        decided: List[Tuple[Pass, str, Optional[str], Optional[str]]] = []

        for p in taken:
            if p.outcome == Outcome.LOST:
                rows.append([Outcome.LOST, p.path, "", p.why])
                continue
            if failure:
                status, where, note = DryStatus.UNPROCESSED, p.path, failure
            else:
                kind, where = jobs.classify(p.copy, t)
                note = ""
                if kind == jobs.PROCESSED:
                    result, why = jobs.preview(folder.output / where, cfg.output_dir, where,
                                               itself=source / p.path, names=names)
                    status = {jobs.PLACED: DryStatus.PROCESS, jobs.DUPLICATE: DryStatus.DUPLICATE,
                              jobs.UNCHANGED: DryStatus.UNCHANGED, jobs.CLASH: DryStatus.CLASH}[result]
                    note = why or ""
                elif kind == jobs.LEFTOVER:
                    note = leftover_reason(job, p.path, where, reasons)
                    status, where = DryStatus.UNPROCESSED, p.path
                else:
                    status, where, note = DryStatus.CONSUMED, "", f"removed by {job.script}"
            decided.append((p, status, where or None, note or None))
            rows.append([status, p.path, where or "", note])

        made: List[Tuple[str, str, Optional[str]]] = []
        if not failure:
            for rel in jobs.extras([p.copy for p in taken], t):
                result, why = jobs.preview(folder.output / rel, cfg.output_dir, rel, names=names)
                status = {jobs.PLACED: DryStatus.EXTRA, jobs.DUPLICATE: DryStatus.DUPLICATE,
                          jobs.UNCHANGED: DryStatus.UNCHANGED, jobs.CLASH: DryStatus.CLASH}[result]
                made.append((rel, status, why))
                rows.append([status, "", rel, why or "made by " + job.script])
        with self.db.transaction():
            for p, status, where, note in decided:
                self.db.passes.wants(p.id, where)
                self.db.passes.decide(p.id, status, note=note)
            for rel, status, why in made:
                self.db.passes.decide(self.db.passes.make(job.id, rel), status, note=why)

        path = self.cfg.reports_dir / f"{job.name}.tsv"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", newline="") as fh:
            out = csv.writer(fh, delimiter="\t", lineterminator="\n")
            out.writerow(["status", "from", "to", "note"])
            for row in rows:
                out.writerow([jobs.escape(v) for v in row])
        os.replace(tmp, path)
        self.db.jobs.update(job.id, report=str(path), folder=None)
        folder.remove()
        return path


def place_of(p: Pass) -> str:
    """Where a file set aside goes in its job's unprocessed folder: as it arrived, or with the
    clashes for one the processor made."""
    return f"{CLASHES}/{p.path}" if p.made else p.path


def finished_file(p: Pass) -> Optional[str]:
    """Where a clash's finished file is kept, relative to the unprocessed folder, if it hasn't
    been placed, thrown away or taken since (look whether it's there). None for a file that isn't
    a clash, and for one revert took back: placing that again would undo the revert."""
    waiting = (Outcome.UNPROCESSED, Outcome.TRASHED, Outcome.CLEARED)      # its original may have gone first
    if p.decision != Outcome.UNPROCESSED or p.outcome not in waiting or p.reverted_at \
            or not p.wanted_path or not p.current_path:
        return None
    if p.made:
        return p.current_path
    return f"{p.current_path.split('/', 1)[0]}/{CLASHES}/{p.wanted_path}"


def in_folder(path: str) -> str:
    """A path in the unprocessed folder, as it is inside its job's folder."""
    return path.split("/", 1)[1]


def leftover_reason(job: Job, path: str, where: str, reasons: Dict[str, str]) -> str:
    """Why an input is a leftover: what the script said in .reasons, else where it was left."""
    script = job.script
    if script == NONE:
        return "not processed: HOPPER_PROCESS is none"
    why = reasons.get(path)
    if why:
        return f"{script}: {why}"
    place = "" if where.startswith(jobs.INPUT + "/") else f" (as {where})"
    return f"left in the job folder by {script}{place}"


def why_lines(job: Job, files: List[Tuple[str, str]]) -> List[str]:
    if job.script == NONE:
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
    """Write (or rewrite, or remove) the note in a job's unprocessed folder: a printout of what
    was said about the files still in it."""
    passes = db.passes.for_job(job.id)
    files = [(in_folder(p.current_path), p.why) for p in passes if p.outcome == Outcome.UNPROCESSED and p.current_path]
    for p in passes:
        finished = None if p.made else finished_file(p)
        if finished and (folder / in_folder(finished)).is_file():
            files.append((in_folder(finished), f"finished by {job.script}: its name was taken"))
    taken = {p.path for p in passes if not p.made}
    path = folder / (WHY_SPARE if WHY in taken else WHY)
    if not files:
        path.unlink(missing_ok=True)
        return None
    if folder.is_dir():
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("\n".join(why_lines(job, files)) + "\n")
        os.replace(tmp, path)
    return path
