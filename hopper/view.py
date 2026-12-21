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
unprocessed); ``location`` is the same as an absolute path on the NAS.
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .spec import contract
from .db import Database
from .jobs import unescape
from .model import KIND_DRY, Event, FileState, Job, JobState, Outcome, job_ref

STALE_SECONDS = 120
Data = Dict[str, Any]


class Hopper:
    """One hopper's data folder, opened for reading."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.db = Database(self.data_dir / "hopper.db", readonly=True)
        try:
            raw = self.db.kv.get("config")
            snapshot: Data = json.loads(raw) if raw else {}
        except BaseException:              # not a hopper's database, or a damaged one
            self.db.close()
            raise
        self.config: Data = snapshot.get("config") or {}
        self.id: Optional[str] = snapshot.get("id")
        about = self.db.kv.get("processor")
        self.processor: Data = json.loads(about) if about else {}

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Hopper":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def name(self) -> str:
        return self.config.get("name") or self.data_dir.name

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

FOLDERS = {"input": "input_dir", "output": "output_dir", "unprocessed": "unprocessed_dir",
           "workspace": "workspace_dir", "data": "data_dir"}


def status(h: Hopper, now: Optional[float] = None) -> Data:
    cfg = h.config
    row = h.db.state.get()
    active = h.db.jobs.active()
    last = next((j for j in h.db.jobs.recent(kind="job", limit=5)
                 if j.state in JobState.FINISHED), None)
    return {
        "name": h.name,
        "id": h.id,
        "version": h.db.kv.get("version"),
        "started_at": h.db.kv.get("started_at"),
        "heartbeat": heartbeat(h, now),
        "status": row.status,
        "detail": row.status_detail,
        "paused": bool(row.paused),
        "waiting": h.db.files.count(FileState.WAITING),
        "reset": {"at": row.reset_at, "mode": row.reset_mode} if row.reset_at else None,
        "folders": {name: cfg.get(key) for name, key in FOLDERS.items()},
        "process": process(h),
        "postprocess": postprocess(h),
        "active_job": job_summary(active) if active else None,
        "last_job": job_summary(last) if last else None,
        "leftovers": leftovers(h),
        "schema": h.db.version(),
    }


def process(h: Hopper) -> Optional[Data]:
    """The hopper's processor: what it's called, where it's from, and what its
    hopper.toml says (consumes: its inputs become something new, so the board paints
    its sleeve red)."""
    written = h.config.get("process")
    if not isinstance(written, str):
        return None
    runs = command(h)
    if runs is None:
        return {"label": written, "written": written, "name": None, "kind": None,
                "source": None, "consumes": None}
    return {**_command(runs), "consumes": h.processor.get("consumes"),
            "commit": h.processor.get("commits", {}).get(str(runs.source))}


def command(h: Hopper) -> Optional[contract.Command]:
    """What it runs, as the contract reads it; None if this code can't."""
    try:
        return contract.read_process(h.config.get("process") or "")
    except contract.ContractError:
        return None


def postprocess(h: Hopper) -> List[Data]:
    """The steps, in order, each as process() describes a processor."""
    written = h.config.get("postprocess")
    if not isinstance(written, list):
        return []
    try:
        steps = contract.read_postprocess("\n".join(written))
    except contract.ContractError:
        return [{"label": w, "written": w, "name": None, "kind": None, "source": None}
                for w in written]
    return [_command(step) for step in steps]


def _command(command: contract.Command) -> Data:
    return {"label": command.shown, "written": command.label, "name": command.name,
            "kind": command.source.kind, "source": str(command.source)}


def leftovers(h: Hopper) -> Data:
    """How many files wait in the unprocessed folder for you, and from how many jobs."""
    return dict(zip(("files", "jobs"), h.db.job_files.leftovers()))


# -- jobs ---------------------------------------------------------------------------------------

def job_summary(job: Job) -> Data:
    return {
        "name": job.name, "id": job.id, "kind": job.kind, "number": job.number,
        "state": job.state,
        "finished": job.state in JobState.FINISHED,
        "ok": job.state == JobState.DONE if job.state in JobState.FINISHED else None,
        "attempt": job.attempt, "created_at": job.created_at, "started_at": job.started_at,
        "finished_at": job.finished_at, "exit_code": job.exit_code, "reason": job.reason,
        "progress": job.progress, "process_script": job.process_script,
        "process_args": job.args,
        "counts": job.counts_dict, "source": job.source, "limit": job.file_limit,
        "report": job.report,
    }


def jobs(h: Hopper, kind: Optional[str] = "job", limit: int = 20,
         before: Optional[int] = None) -> Data:
    """Newest first. Pass the result's ``next`` as ``before`` for the page after."""
    found = h.db.jobs.recent(kind=kind, limit=limit, before=before)
    return {"jobs": [job_summary(j) for j in found],
            "next": found[-1].id if len(found) == limit else None}


def _location(h: Hopper, outcome: Optional[str], final_path: Optional[str],
              kind: str) -> Optional[str]:
    if not final_path or kind == KIND_DRY:
        return None
    folder = {Outcome.PROCESSED: "output_dir", Outcome.DUPLICATE: "output_dir",
              Outcome.UNPROCESSED: "unprocessed_dir"}.get(outcome or "")
    if not folder or not h.config.get(folder):
        return None
    return str(Path(h.config[folder]) / final_path)


def job(h: Hopper, name: str) -> Optional[Data]:
    """One job in full: every file, every extra, every postprocess run."""
    j = h.find_job(name)
    if j is None:
        return None
    data = job_summary(j)
    data["files"] = [{
        "path": f.path, "size": f.size, "outcome": f.outcome, "final_path": f.final_path,
        "location": _location(h, f.outcome, f.final_path, j.kind),
        "reason": f.reason, "removed": f.removed,
        "reverted": f.reverted, "reverted_from": f.reverted_from,
        "inode": f.inode, "staged_inode": f.staged_inode,
    } for f in h.db.job_files.for_job(j.id)]
    data["extras"] = [{"path": x.path, "outcome": x.outcome, "final_path": x.final_path,
                       "reason": x.reason,
                       "location": _location(h, x.outcome, x.final_path, j.kind),
                       "reverted": x.reverted, "reverted_from": x.reverted_from,
                       "inode": x.inode}
                      for x in h.db.extras.for_job(j.id)]
    data["post_runs"] = [{"script": r.script, "position": r.position, "started_at": r.started_at,
                          "finished_at": r.finished_at, "exit_code": r.exit_code,
                          "reason": r.reason} for r in h.db.post_runs.for_job(j.id)]
    log = h.data_dir / "logs" / f"{j.name}.log"
    data["log"] = str(log) if log.exists() else None
    return data


def unprocessed(h: Hopper, limit: int = 50) -> Data:
    """Jobs with files waiting in the unprocessed folder, newest first, with those files:
    the inputs it left, and the files its processor made that it couldn't place (extras,
    kept under _extras/). Each file's location is its full path there."""
    result = []
    for j in h.db.jobs.with_leftovers(limit=limit):
        files = [f for f in h.db.job_files.for_job(j.id) if f.outcome == Outcome.UNPROCESSED]
        made = [x for x in h.db.extras.for_job(j.id) if x.outcome == Outcome.UNPROCESSED]
        first = next((r.final_path for r in files + made if r.final_path), None)
        folder = first.split("/", 1)[0] if first else None
        base = h.config.get("unprocessed_dir")
        result.append({
            **job_summary(j),
            "folder": str(Path(base) / folder) if folder and base else None,
            "files": [{"path": f.path, "reason": f.reason, "final_path": f.final_path,
                       "location": _location(h, f.outcome, f.final_path, j.kind),
                       "reverted": f.reverted, "reverted_from": f.reverted_from}
                      for f in files],
            "extras": [{"path": x.path, "reason": x.reason, "final_path": x.final_path,
                        "location": _location(h, x.outcome, x.final_path, j.kind)}
                       for x in made],
        })
    return {"jobs": result}


# -- following a file from one hopper to the next ----------------------------------------------

def taken_by(h: Hopper, path: str, inode: int) -> List[Data]:
    """This hopper's jobs that took a file: path where it arrived (relative to the input
    folder), inode as it was there. How a web UI follows a file into the next hopper of a
    pipeline: one hopper's placed file is the next one's original."""
    return [{"job": j.name, "kind": "file", "path": f.path, "outcome": f.outcome,
             "final_path": f.final_path, "reverted": f.reverted,
             "location": _location(h, f.outcome, f.final_path, j.kind)}
            for j, f in h.db.job_files.taking(path, inode)]


def placed_as(h: Hopper, final_path: str, inode: int) -> List[Data]:
    """This hopper's jobs that placed a file at final_path (relative to the output folder)
    with this inode: an input it processed, or a file its script made. The way back up a
    pipeline."""
    found = [{"job": j.name, "kind": "file", "path": f.path, "outcome": f.outcome,
              "final_path": f.final_path, "reverted": f.reverted}
             for j, f in h.db.job_files.placing(final_path, inode)]
    found += [{"job": j.name, "kind": "extra", "path": x.path, "outcome": x.outcome,
               "final_path": x.final_path, "reverted": x.reverted}
              for j, x in h.db.extras.placing(final_path, inode)]
    return found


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
    return {**job_summary(j), "rows": rows}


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
