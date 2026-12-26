"""View: everything there is to know about a hopper, as plain data.

This is the surface a web UI (or anything else) builds on. It only reads:
the database, opened read-only, and a few files in the data folder (the
heartbeat, job logs, dry-run reports). Every function returns dicts and
lists of text, numbers, booleans and None, ready for ``json.dumps``; the
CLI's ``--json`` output is exactly what these return.

To change something, write a request with ``hopper.inbox.submit``.

A group's web UI mounts the group's folder (``/volume1/docker/hopper/media``
as ``/hoppers``), finds every hopper's data folder in it with ``discover``,
opens each with ``Hopper`` and shows ``status`` for each. A hopper whose
heartbeat is older than ``STALE_SECONDS`` is down.

Paths in these results: ``path`` is relative to the folder a job read (the
input folder); ``final_path`` is relative to the folder its outcome names
(the output folder for processed and duplicate, the unprocessed folder for
unprocessed); ``location`` is the same as an absolute path on the NAS, in the
folders the job had, if the hopper's have been changed since.

A database from before schema 4 says what the hopper is and nothing more here
(``Hopper.old``): it's upgraded when the hopper next starts.
"""
from __future__ import annotations

import csv
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import old
from .spec import contract, folders, resolved
from .db import SCHEMA_VERSION, Database, DatabaseError     # a reader says what it can't read with these two
from .jobs import unescape
from .model import KIND_DRY, Event, FileState, Job, JobState, Outcome, Pass, job_ref

STALE_SECONDS = 120
Data = Dict[str, Any]


class Hopper:
    """One hopper's data folder, opened for reading."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.db = Database(self.data_dir / "hopper.db", readonly=True)
        self.hopper: Optional[contract.Hopper] = None       # what it is; None if that can't be read
        self.about: Data = {}                               # what setup found about its code
        self.version: Optional[str] = None                  # of hopper itself
        try:
            self.schema = self.db.version()
            if self.schema < old.FIRST_WITH_CONFIGS:
                found = old.snapshot(self.db.kv.get("config"))
                self.hopper, self.version = old.hopper(found.get("config")), found.get("version")
            else:
                self._read_config()
            self.id: Optional[str] = self.db.kv.get("hopper_id")
        except BaseException:              # not a hopper's database, or a damaged one
            self.db.close()
            raise

    def _read_config(self) -> None:
        """What it runs with now. A hopper newer than this code may say it in a form this code
        doesn't know: then it's only known by its folder's name."""
        try:
            ran = self.db.configs.current()
            if ran is not None:
                self.version, self.about, self.hopper = ran.version, ran.said, ran.hopper
        except (contract.ContractError, sqlite3.Error, ValueError, KeyError, TypeError):
            if self.schema <= SCHEMA_VERSION:
                raise

    @property
    def is_old(self) -> bool:
        return self.schema < old.FIRST_WITH_CONFIGS

    def check(self) -> None:
        """Raise DatabaseError if this code can't read its jobs."""
        if self.is_old:
            raise DatabaseError(f"{self.name} hasn't started with this version of hopper yet: its database is "
                                "upgraded when it does")

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Hopper":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def name(self) -> str:
        if self.hopper is not None:
            return self.hopper.name
        folder = self.data_dir
        return folder.parent.name if folder.name == "data" else folder.name

    @property
    def folders(self) -> Dict[str, Optional[str]]:
        where = folders.resolve(self.hopper) if self.hopper else None
        return {name: getattr(where, name, None) for name in ("input", "output", "unprocessed", "workspace")}

    def find_job(self, name: str) -> Optional[Job]:
        try:
            return self.db.jobs.find(job_ref(name))
        except ValueError:
            return None


def discover(root: Path) -> List[Path]:
    """Data folders holding a hopper database: root itself, or a folder directly in it,
    or the data/ folder of one (a group folder: <group>/<hopper>/data)."""
    root = Path(root)
    found = [root] if (root / "hopper.db").is_file() else []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if (d / "hopper.db").is_file():
                found.append(d)
            elif (d / "data" / "hopper.db").is_file():
                found.append(d / "data")
    return found


# -- liveness -----------------------------------------------------------------------------------

def heartbeat(h: Hopper, now: Optional[float] = None) -> Data:
    now = time.time() if now is None else now
    try:
        beat = json.loads((h.data_dir / "heartbeat").read_text())
    except (OSError, ValueError):
        return {"up": False, "at": None, "age_seconds": None}
    age = max(0, int(now - beat.get("at", 0)))
    return {"up": age <= STALE_SECONDS, "at": beat.get("at"), "age_seconds": age,
            "pid": beat.get("pid"), "version": beat.get("version")}


# -- status -------------------------------------------------------------------------------------

def status(h: Hopper, now: Optional[float] = None) -> Data:
    row = h.db.state.get()
    active = h.db.jobs.active()
    last = next((j for j in h.db.jobs.recent(kind="job", limit=5)
                 if j.state in JobState.FINISHED), None)
    return {
        "name": h.name,
        "id": h.id,
        "version": h.version,
        "started_at": h.db.kv.get("started_at"),
        "heartbeat": heartbeat(h, now),
        "status": row.status,
        "detail": row.status_detail,
        "paused": bool(row.paused),
        "waiting": h.db.files.count(FileState.WAITING),
        "reset": {"at": row.reset_at, "mode": row.reset_mode} if row.reset_at else None,
        "folders": {**h.folders, "data": str(h.data_dir)},
        "process": process(h),
        "postprocess": postprocess(h),
        "config": config(h),
        "active_job": job_summary(h, active) if active else None,
        "last_job": job_summary(h, last) if last else None,
        "leftovers": leftovers(h),
        "schema": h.schema,
    }


def config(h: Hopper) -> Optional[Data]:
    """What it runs with: since when, and the digest (``resolved.digest``) that says whether it's
    what somebody meant to deploy. The whole of it is config.json in the data folder."""
    ran = h.db.configs.current()
    return {"digest": resolved.digest(json.loads(ran.item)), "format": ran.format,
            "first_used": ran.first_used} if ran else None


def process(h: Hopper) -> Optional[Data]:
    """The hopper's processor: what it's called, where it's from, and what its
    hopper.toml says (consumes: its inputs become something new, so the board paints
    its sleeve red)."""
    if h.hopper is None or h.hopper.process is None:
        return None
    runs = h.hopper.process
    return {**_command(runs), "consumes": h.about.get("consumes"),
            "commit": (h.about.get("commits") or {}).get(str(runs.source))}


def postprocess(h: Hopper) -> List[Data]:
    """The steps, in order, each as process() describes a processor."""
    return [_command(step) for step in h.hopper.postprocess] if h.hopper else []


def _command(command: contract.Command) -> Data:
    return {"label": command.shown, "written": command.label, "name": command.name,
            "kind": command.source.kind, "source": str(command.source)}


def leftovers(h: Hopper) -> Data:
    """How many files wait in the unprocessed folder for you, and from how many jobs."""
    return dict(zip(("files", "jobs"), h.db.passes.leftovers()))


# -- jobs ---------------------------------------------------------------------------------------

def job_summary(h: Hopper, job: Job) -> Data:
    return {
        "name": job.name, "id": job.id, "kind": job.kind, "number": job.number,
        "state": job.state,
        "finished": job.state in JobState.FINISHED,
        "ok": job.state == JobState.DONE if job.state in JobState.FINISHED else None,
        "attempt": job.attempt, "created_at": job.created_at, "started_at": job.started_at,
        "finished_at": job.finished_at, "exit_code": job.exit_code, "reason": job.reason,
        "progress": job.progress, "process_script": job.script if job.ran else None,
        "process_args": job.args,
        "counts": h.db.passes.counts(job), "source": job.source, "limit": job.file_limit,
        "report": job.report,
    }


def jobs(h: Hopper, kind: Optional[str] = "job", limit: int = 20,
         before: Optional[int] = None) -> Data:
    """Newest first. Pass the result's ``next`` as ``before`` for the page after."""
    found = h.db.jobs.recent(kind=kind, limit=limit, before=before)
    return {"jobs": [job_summary(h, j) for j in found],
            "next": found[-1].id if len(found) == limit else None}


def _location(h: Hopper, job: Job, p: Pass) -> Optional[str]:
    """Where a file is, in full: in the folder its outcome names, of the ones its job had."""
    if not p.current_path or job.kind == KIND_DRY:
        return None
    name = {Outcome.PROCESSED: "output", Outcome.DUPLICATE: "output",
            Outcome.UNPROCESSED: "unprocessed"}.get(p.outcome or "")
    folder = (getattr(job.hopper, name) if job.hopper else h.folders[name]) if name else None
    return str(Path(folder) / p.current_path) if folder else None


def _file(h: Hopper, job: Job, p: Pass) -> Data:
    """What every list of files says about one: where it is, and the reason, in a line; the two
    halves of that are why it was set aside, and its fate: what has happened to it since."""
    return {"path": p.path, "outcome": p.outcome, "decision": p.decision,
            "final_path": p.wanted_path if job.kind == KIND_DRY else p.current_path,
            "location": _location(h, job, p),
            "reason": p.why or None, "why": p.reason, "fate": p.fate_note,
            "reverted": p.reverted_at, "reverted_from": p.reverted_from}


def job(h: Hopper, name: str) -> Optional[Data]:
    """One job in full: every file, every extra, every postprocess run."""
    j = h.find_job(name)
    if j is None:
        return None
    data = job_summary(h, j)
    where = folders.resolve(j.hopper) if j.hopper else None
    data["folders"] = {name: getattr(where, name) if where else h.folders[name]
                       for name in ("input", "output", "unprocessed")}      # as they were when it ran
    passes = h.db.passes.for_job(j.id)
    data["files"] = [{**_file(h, j, p), "size": p.size, "removed": p.removed_at,
                      "inode": p.original_inode, "staged_inode": p.inode,
                      "sha256": p.original_sha256, "placed_sha256": p.sha256,
                      "said": [{"by": r.author, "at": r.at, "text": r.text}
                               for r in h.db.passes.said_of(p.file_id)]}
                     for p in passes if not p.made]
    data["extras"] = [{**_file(h, j, p), "inode": p.inode, "placed_sha256": p.sha256} for p in passes if p.made]
    data["post_runs"] = [{"script": r.script, "position": r.position, "started_at": r.started_at,
                          "finished_at": r.finished_at, "exit_code": r.exit_code,
                          "reason": r.reason} for r in h.db.post_runs.for_job(j.id)]
    log = h.data_dir / "logs" / f"{j.name}.log"
    data["log"] = str(log) if log.exists() else None
    return data


def unprocessed(h: Hopper, limit: int = 50) -> Data:
    """Jobs with files waiting in the unprocessed folder, newest first, with those files:
    the inputs it left, and the files its processor made that it couldn't place (extras,
    kept under .clash/, or .revert/ once revert has taken them back). Each file's location is its full path there."""
    result = []
    for j in h.db.jobs.with_leftovers(limit=limit):
        left = [p for p in h.db.passes.for_job(j.id) if p.outcome == Outcome.UNPROCESSED]
        first = next((p.current_path for p in left if p.current_path), None)
        base = j.hopper.unprocessed if j.hopper else h.folders["unprocessed"]
        result.append({
            **job_summary(h, j),
            "folder": str(Path(base) / first.split("/", 1)[0]) if first and base else None,
            "files": [_file(h, j, p) for p in left if not p.made],
            "extras": [_file(h, j, p) for p in left if p.made],
        })
    return {"jobs": result}


# -- following a file from one hopper to the next ----------------------------------------------

def taken_by(h: Hopper, path: str, inode: int) -> List[Data]:
    """This hopper's jobs that took a file: path where it arrived (relative to the input
    folder), inode as it was there. How a web UI follows a file into the next hopper of a
    pipeline: one hopper's placed file is the next one's original."""
    return [{**_step(h, j, p), "location": _location(h, j, p)} for j, p in h.db.passes.taking(path, inode)]


def placed_as(h: Hopper, final_path: str, inode: int) -> List[Data]:
    """This hopper's jobs that placed a file at final_path (relative to the output folder)
    with this inode: an input it processed, or a file its script made. The way back up a
    pipeline."""
    return [_step(h, j, p) for j, p in h.db.passes.placing(final_path, inode)]


def set_aside_as(h: Hopper, final_path: str, inode: int) -> List[Data]:
    """The same for a file it set aside, at final_path in its unprocessed folder: the way back
    up from the hopper that tries what this one couldn't do."""
    return [_step(h, j, p) for j, p in h.db.passes.setting_aside(final_path, inode)]


def _step(h: Hopper, job: Job, p: Pass) -> Data:
    return {"job": job.name, "kind": "extra" if p.made else "file", "path": p.path, "outcome": p.outcome,
            "final_path": p.current_path, "reverted": p.reverted_at,
            "reason": p.why or None}


def waiting(h: Hopper) -> Data:
    return {"files": [
        {"path": f.path, "size": f.size, "first_seen": f.first_seen, "last_change": f.last_change}
        for f in h.db.files.waiting()]}


def history(h: Hopper, job_name: Optional[str] = None, limit: int = 50,
            before: Optional[int] = None) -> Data:
    events = h.db.history.recent(limit=limit, before=before, job=job_name)
    return {"events": [event(e) for e in events],
            "next": events[-1].id if len(events) == limit else None}


def event(e: Event) -> Data:
    return {"id": e.id, "at": e.at, "job": e.job, "event": e.event, "detail": e.detail}


def report(h: Hopper, name: str) -> Optional[Data]:
    """A dry run's report: what each file would have become."""
    j = h.find_job(name)
    if j is None or j.kind != KIND_DRY:
        return None
    rows: List[Data] = []
    path = h.data_dir / "dry-runs" / f"{j.name}.tsv"
    if path.is_file():
        with open(path, newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                rows.append({k: unescape(v or "") for k, v in row.items()})
    return {**job_summary(h, j), "rows": rows}


def log(h: Hopper, name: str, tail: int = 200) -> Optional[Data]:
    """A job's log: its last tail lines (0: all of it)."""
    j = h.find_job(name)
    if j is None:
        return None
    path = h.data_dir / "logs" / f"{j.name}.log"
    return {"name": j.name, "path": str(path), "lines": tail_lines(path, tail)}


def tail_lines(path: Path, n: int, block: int = 1 << 16) -> List[str]:
    """The last n lines of a text file (every line for n = 0), reading only as much of its
    end as they take: an encode's log can be large, and the web UI asks every few seconds."""
    try:
        with open(path, "rb") as fh:
            if n <= 0:
                data = fh.read()
            else:
                end = fh.seek(0, 2)
                start, data = end, b""
                while start > 0 and data.count(b"\n") <= n:
                    start = max(0, start - block)
                    fh.seek(start)
                    data = fh.read(end - start)
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    return lines[-n:] if n > 0 else lines
