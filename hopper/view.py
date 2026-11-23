"""View: everything there is to know about a hopper, as plain data.

This is the surface a web UI (or anything else) builds on. It only reads:
the database, opened read-only, and a few files in the data folder (the
heartbeat, job logs, dry-run reports). Every function returns dicts and
lists of text, numbers, booleans and None, ready for ``json.dumps``; the
CLI's ``--json`` output is exactly what these return.

To change something, write a request with ``hopper.inbox.submit``.

A web UI watching several hoppers mounts their data folders side by side
(``/hoppers/movies``, ``/hoppers/tv`` ...), finds them with ``discover``,
opens each with ``Hopper`` and shows ``status`` for each. A hopper whose
heartbeat is older than ``STALE_SECONDS`` is down.

Paths in these results: ``path`` is relative to the folder a job read (the
watch folder); ``final_path`` is relative to the folder its outcome names
(processed_dir for processed and duplicate, unprocessed_dir for
unprocessed); ``location`` is the same as an absolute path on the NAS.
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .db import Database
from .model import KIND_DRY, Event, Job, JobState, Outcome, parse_job_name

STALE_SECONDS = 120
Data = Dict[str, Any]


class Hopper:
    """One hopper's data folder, opened for reading."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.db = Database(self.data_dir / "hopper.db", readonly=True)
        raw = self.db.kv.get("config")
        self.config: Data = json.loads(raw) if raw else {"settings": {}, "pipelines": []}

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Hopper":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def instance(self) -> str:
        return self.config.get("settings", {}).get("instance") or self.data_dir.name

    def pipeline_config(self, name: str) -> Data:
        for p in self.config.get("pipelines", []):
            if p.get("name") == name:
                return p
        return {}

    def find_job(self, name: str) -> Optional[Job]:
        kind, number = parse_job_name(name)
        return self.db.jobs.find(kind, number)


def discover(root: Path) -> List[Path]:
    """Data folders holding a hopper database: root itself, or the folders directly in it."""
    root = Path(root)
    found = [root] if (root / "hopper.db").is_file() else []
    if root.is_dir():
        found += sorted(d for d in root.iterdir() if (d / "hopper.db").is_file())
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
    pipelines = []
    for row in h.db.pipelines.all():
        cfg = h.pipeline_config(row.name)
        active = h.db.jobs.active(row.name)
        last = next((j for j in h.db.jobs.recent(kind="job", pipeline=row.name, limit=5)
                     if j.state in JobState.FINISHED), None)
        pipelines.append({
            "name": row.name,
            "status": row.status,
            "detail": row.status_detail,
            "paused": bool(row.paused),
            "in_config": bool(cfg),
            "waiting": h.db.files.count(row.name, "waiting"),
            "reset": {"at": row.reset_at, "mode": row.reset_mode} if row.reset_at else None,
            "folders": {k: cfg.get(k) for k in ("watch_dir", "processed_dir", "unprocessed_dir",
                                                 "scratch_dir")},
            "process_script": cfg.get("process_script"),
            "postprocess_scripts": cfg.get("postprocess_scripts"),
            "active_job": job_summary(active) if active else None,
            "last_job": job_summary(last) if last else None,
        })
    return {
        "instance": h.instance,
        "version": h.db.kv.get("version"),
        "started_at": h.db.kv.get("started_at"),
        "heartbeat": heartbeat(h, now),
        "pipelines": pipelines,
    }


# -- jobs ---------------------------------------------------------------------------------------

def job_summary(job: Job) -> Data:
    return {
        "name": job.name, "id": job.id, "kind": job.kind, "pipeline": job.pipeline,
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


def jobs(h: Hopper, kind: Optional[str] = "job", pipeline: Optional[str] = None,
         limit: int = 20, before: Optional[int] = None) -> Data:
    """Newest first. Pass the result's ``next`` as ``before`` for the page after."""
    found = h.db.jobs.recent(kind=kind, limit=limit, before=before, pipeline=pipeline)
    return {"jobs": [job_summary(j) for j in found],
            "next": found[-1].id if len(found) == limit else None}


def _location(h: Hopper, pipeline: str, outcome: Optional[str], final_path: Optional[str],
              kind: str) -> Optional[str]:
    if not final_path or kind == KIND_DRY:
        return None
    cfg = h.pipeline_config(pipeline)
    folder = {Outcome.PROCESSED: "processed_dir", Outcome.DUPLICATE: "processed_dir",
              Outcome.UNPROCESSED: "unprocessed_dir"}.get(outcome or "")
    if not folder or not cfg.get(folder):
        return None
    return str(Path(cfg[folder]) / final_path)


def job(h: Hopper, name: str) -> Optional[Data]:
    """One job in full: every file, every extra, every postprocess run."""
    j = h.find_job(name)
    if j is None:
        return None
    data = job_summary(j)
    data["files"] = [{
        "path": f.path, "size": f.size, "outcome": f.outcome, "final_path": f.final_path,
        "location": _location(h, j.pipeline, f.outcome, f.final_path, j.kind),
        "reason": f.reason,
    } for f in h.db.job_files.for_job(j.id)]
    data["extras"] = [{"path": x.path, "outcome": x.outcome, "final_path": x.final_path,
                       "reason": x.reason,
                       "location": _location(h, j.pipeline, x.outcome, x.final_path, j.kind)}
                      for x in h.db.extras.for_job(j.id)]
    data["post_runs"] = [{"script": r.script, "position": r.position, "started_at": r.started_at,
                          "finished_at": r.finished_at, "exit_code": r.exit_code,
                          "reason": r.reason} for r in h.db.post_runs.for_job(j.id)]
    log = h.data_dir / "logs" / f"{j.name}.log"
    data["log"] = str(log) if log.exists() else None
    return data


def unprocessed(h: Hopper, pipeline: Optional[str] = None, limit: int = 50) -> Data:
    """Jobs that left files in their unprocessed folder, newest first, with those files."""
    result = []
    for j in h.db.jobs.with_leftovers(limit=limit, pipeline=pipeline):
        files = [f for f in h.db.job_files.for_job(j.id) if f.outcome == Outcome.UNPROCESSED]
        folder = files[0].final_path.split("/", 1)[0] if files and files[0].final_path else None
        cfg = h.pipeline_config(j.pipeline)
        result.append({
            **job_summary(j),
            "folder": str(Path(cfg["unprocessed_dir"]) / folder)
            if folder and cfg.get("unprocessed_dir") else None,
            "files": [{"path": f.path, "reason": f.reason, "final_path": f.final_path}
                      for f in files],
        })
    return {"jobs": result}


def waiting(h: Hopper, pipeline: Optional[str] = None) -> Data:
    names = [pipeline] if pipeline else [p.name for p in h.db.pipelines.all()]
    return {"pipelines": [{"name": n, "files": [
        {"path": f.path, "size": f.size, "first_seen": f.first_seen, "last_change": f.last_change}
        for f in h.db.files.waiting(n)]} for n in names]}


def history(h: Hopper, pipeline: Optional[str] = None, job_name: Optional[str] = None,
            limit: int = 50, before: Optional[int] = None) -> Data:
    events = h.db.history.recent(limit=limit, before=before, pipeline=pipeline, job=job_name)
    return {"events": [event(e) for e in events],
            "next": events[-1].id if len(events) == limit else None}


def event(e: Event) -> Data:
    return {"id": e.id, "at": e.at, "pipeline": e.pipeline, "job": e.job, "event": e.event,
            "detail": e.detail}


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
                rows.append({k: _unescape(v or "") for k, v in row.items()})
    return {**job_summary(j), "rows": rows}


def log(h: Hopper, name: str, tail: int = 200) -> Optional[Data]:
    j = h.find_job(name)
    if j is None:
        return None
    path = h.data_dir / "logs" / f"{j.name}.log"
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    return {"name": j.name, "path": str(path), "lines": lines[-tail:] if tail else lines}


def _unescape(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            out.append({"t": "\t", "n": "\n", "\\": "\\"}.get(text[i + 1], text[i:i + 2]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)
