"""Controls: carries out the requests the CLI and the web UI leave in the inbox.

Each request gets an answer, ok or not, with a sentence saying what happened
(see ``inbox`` for the requests themselves). A request that can't be carried
out changes nothing.
"""
from __future__ import annotations

import json
import logging
import os
import shlex
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

from . import fsops, inbox, scripts
from .config import Config, Pipeline
from .db import Database
from .inventory import Inventory
from .lifecycle import Lifecycle
from .model import KIND_DRY, KIND_JOB, FileState, Job, JobState, Outcome, parse_job_name
from .publisher import write_why

log = logging.getLogger("hopper")

Answer = Tuple[bool, str, Dict]


class Controls:
    def __init__(self, config: Config, db: Database, inventory: Inventory, lifecycle: Lifecycle):
        self.config = config
        self.settings = config.settings
        self.db = db
        self.inventory = inventory
        self.lifecycle = lifecycle
        self.handlers: Dict[str, Callable[[inbox.Request], Answer]] = {
            "pause": self.pause, "resume": self.resume, "stop": self.stop, "retry": self.retry,
            "reset": self.reset, "post": self.post, "dry_run": self.dry_run,
        }

    def handle_all(self) -> int:
        """Carry out every request waiting. Returns how many there were."""
        n = 0
        folder = self.settings.requests_dir
        for path, req, problem in inbox.pending(folder):
            n += 1
            if req is None:
                inbox.reply(folder, path, None, False, f"can't read the request: {problem}")
                continue
            try:
                ok, message, extra = self.handlers[req.action](req)
            except Refused as exc:
                ok, message, extra = False, str(exc), {}
            except Exception as exc:            # never let a request stop the manager
                log.exception("request %s failed", req.id)
                ok, message, extra = False, f"failed: {exc}", {}
            self.db.history.add(f"request {req.action}", req.get("pipeline"), req.get("job"),
                                f"{'ok' if ok else 'refused'}: {message} (by {req.get('by', '?')})")
            inbox.reply(folder, path, req.id, ok, message, **extra)
        return n

    # -- finding what a request is about --------------------------------------------------------

    def pipeline(self, name: Optional[str]) -> Pipeline:
        if not name:
            if len(self.config.pipelines) == 1:
                return self.config.pipelines[0]
            raise Refused("which pipeline? this hopper has " + ", ".join(self.config.names))
        try:
            return self.config.pipeline(name)
        except KeyError:
            raise Refused(f"no pipeline named {name!r}; this hopper has "
                          + ", ".join(self.config.names)) from None

    def job(self, name: str) -> Job:
        try:
            kind, number = parse_job_name(name)
        except ValueError as exc:
            raise Refused(str(exc)) from None
        job = self.db.jobs.find(kind, number)
        if job is None:
            raise Refused(f"no {name} here")
        return job

    # -- the requests ----------------------------------------------------------------------------

    def pause(self, req: inbox.Request) -> Answer:
        p = self.pipeline(req.get("pipeline"))
        self.db.pipelines.ensure(p.name)
        self.db.pipelines.set_paused(p.name, True)
        return True, f"{p.name} paused: no new jobs start (a running one finishes)", {}

    def resume(self, req: inbox.Request) -> Answer:
        p = self.pipeline(req.get("pipeline"))
        self.db.pipelines.ensure(p.name)
        self.db.pipelines.set_paused(p.name, False)
        return True, f"{p.name} resumed", {}

    def stop(self, req: inbox.Request) -> Answer:
        if req.get("job"):
            job = self.job(req.get("job"))
        else:
            p = self.pipeline(req.get("pipeline"))
            job = self.db.jobs.active(p.name) or self._queued(p.name)
            if job is None:
                raise Refused(f"{p.name} has no job running")
        if job.state not in JobState.ACTIVE + (JobState.QUEUED,):
            raise Refused(f"{job.name} isn't running ({job.state})")
        message = self.lifecycle.stop(job, f"stopped by request (by {req.get('by', '?')})")
        return True, message, {"job": job.name}

    def _queued(self, pipeline: str) -> Optional[Job]:
        for job in self.db.jobs.recent(kind=KIND_DRY, pipeline=pipeline, limit=50):
            if job.state == JobState.QUEUED:
                return job
        return None

    def retry(self, req: inbox.Request) -> Answer:
        """Queue a job's leftovers again, from their originals in the watch folder."""
        job = self.job(req.get("job"))
        if job.kind != KIND_JOB:
            raise Refused("dry runs can't be retried; start another")
        if job.state not in JobState.FINISHED:
            raise Refused(f"{job.name} hasn't finished yet ({job.state})")
        p = self.pipeline(job.pipeline)
        queued, stuck = [], []
        for jf in self.db.job_files.for_job(job.id):
            if jf.outcome != Outcome.UNPROCESSED:
                continue
            row = self.db.files.get(p.name, jf.path)
            try:
                same = (p.watch_dir / jf.path).lstat().st_ino == jf.inode
            except OSError:
                same = False
            if not same or row is None or row.inode != jf.inode or row.state == FileState.IN_JOB:
                stuck.append(jf.path)
                continue
            with self.db.transaction():
                self.db.files.set_state([row.id], FileState.WAITING)
                self.db.job_files.decide(job.id, jf.path, Outcome.RETRIED, None,
                                         f"queued again by retry ({jf.reason})")
            if jf.final_path:
                (p.unprocessed_dir / jf.final_path).unlink(missing_ok=True)
            queued.append(jf.path)
        folder = self.lifecycle.post.unprocessed_folder(job, p)
        if folder.is_dir():
            write_why(folder, job, self.db)
            fsops.remove_empty_dirs(folder, keep_root=False)
        if not queued and not stuck:
            raise Refused(f"{job.name} has no leftovers to retry")
        message = f"{len(queued)} files from {job.name} queued again"
        if stuck:
            message += (f"; {len(stuck)} can't be (their originals have left or changed in the "
                        f"watch folder) and stay in {folder}")
        return bool(queued), message, {"queued": queued, "stuck": stuck}

    def reset(self, req: inbox.Request) -> Answer:
        p = self.pipeline(req.get("pipeline"))
        mode = req.get("mode")
        self.db.pipelines.ensure(p.name)
        if mode == "now":
            result = self.inventory.scan(p, as_handled=True)
            if result.errors:
                raise Refused(f"can't read all of {p.watch_dir}: {result.errors[0]}")
            n = self.db.files.handle_all(p.name)
            self.db.pipelines.set_reset(p.name, mode)
            return True, (f"{p.name} reset now: everything in {p.watch_dir} counts as seen"
                          + (f" ({n} files that were waiting won't be processed)" if n else "")), {}
        self.db.files.forget(p.name)
        self.db.pipelines.set_reset(p.name, mode)
        result = self.inventory.scan(p)
        return True, (f"{p.name} reset null: {result.arrived} files in {p.watch_dir} are new and "
                      f"will be processed once it has been quiet for {p.quiet_seconds} seconds"), {}

    def post(self, req: inbox.Request) -> Answer:
        job = self.job(req.get("job"))
        if job.kind != KIND_JOB:
            raise Refused("dry runs have no postprocess")
        if job.state not in JobState.FINISHED:
            raise Refused(f"{job.name} hasn't finished yet ({job.state})")
        active = self.db.jobs.active(job.pipeline)
        if active:
            raise Refused(f"{job.pipeline} is busy with {active.name}; try again when it's done")
        self.db.jobs.update(job.id, state=JobState.POST, post_index=0)
        return True, f"{job.name}: postprocess scripts will run again", {"job": job.name}

    def dry_run(self, req: inbox.Request) -> Answer:
        p = self.pipeline(req.get("pipeline"))
        source = Path(req.get("source") or p.watch_dir)
        if not source.is_absolute():
            raise Refused(f"source must be an absolute path, not {source}")
        if not source.is_dir():
            raise Refused(f"{source} isn't a folder this hopper can see")
        if fsops.inside(source, p.scratch_dir):
            raise Refused("a dry run can't read hopper's own scratch folder")
        try:
            named = shlex.split(req.get("process")) if req.get("process") else None
        except ValueError as exc:
            raise Refused(f"process: {exc}") from None
        try:
            script = self.lifecycle.resolve(p, named)
        except scripts.ScriptError as exc:
            raise Refused(str(exc)) from None
        if not os.access(source, os.R_OK | os.X_OK):
            raise Refused(f"can't read {source}")
        job = self.db.jobs.create(KIND_DRY, p.name, state=JobState.QUEUED,
                                  process_script=script.name,
                                  process_args=json.dumps(list(script.args)) if script.args else None,
                                  source=str(source), file_limit=req.get("limit"))
        busy = self.db.jobs.active(p.name)
        when = f"after {busy.name}" if busy else "now"
        return True, f"{job.name} queued: {script.label} over {source}, starting {when}", \
            {"job": job.name}


class Refused(Exception):
    """A request that can't be carried out, and why."""
