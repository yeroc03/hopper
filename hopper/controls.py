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
from .config import Config
from .db import Database
from .inventory import Inventory
from .lifecycle import Lifecycle
from .model import KIND_DRY, KIND_JOB, FileState, Job, JobState, Outcome, job_ref
from .publisher import write_why

log = logging.getLogger("hopper")

Answer = Tuple[bool, str, Dict]


class Controls:
    def __init__(self, cfg: Config, db: Database, inventory: Inventory, lifecycle: Lifecycle):
        self.cfg = cfg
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
        folder = self.cfg.requests_dir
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
            self.db.history.add(f"request {req.action}", req.get("job"),
                                f"{'ok' if ok else 'refused'}: {message} (by {req.get('by', '?')})")
            inbox.reply(folder, path, req.id, ok, message, **extra)
        return n

    # -- finding what a request is about --------------------------------------------------------

    def job(self, name: Optional[str]) -> Job:
        try:
            ref = job_ref(name or "")
        except ValueError as exc:
            raise Refused(str(exc)) from None
        job = self.db.jobs.find(ref)
        if job is None:
            raise Refused(f"no {name} here")
        return job

    # -- the requests ----------------------------------------------------------------------------

    def pause(self, req: inbox.Request) -> Answer:
        self.db.state.set_paused(True)
        return True, f"{self.cfg.name} paused: no new jobs start (a running one finishes)", {}

    def resume(self, req: inbox.Request) -> Answer:
        self.db.state.set_paused(False)
        return True, f"{self.cfg.name} resumed", {}

    def stop(self, req: inbox.Request) -> Answer:
        if req.get("job"):
            job = self.job(req.get("job"))
        else:
            job = self.db.jobs.active() or self._queued()
            if job is None:
                raise Refused(f"{self.cfg.name} has no job running")
        if job.state not in JobState.ACTIVE + (JobState.QUEUED,):
            raise Refused(f"{job.name} isn't running ({job.state})")
        message = self.lifecycle.stop(job, f"stopped by request (by {req.get('by', '?')})")
        return True, message, {"job": job.name}

    def _queued(self) -> Optional[Job]:
        for job in self.db.jobs.recent(kind=KIND_DRY, limit=50):
            if job.state == JobState.QUEUED:
                return job
        return None

    def retry(self, req: inbox.Request) -> Answer:
        """Put a job's leftovers through again. A leftover whose original is still in the
        input folder is queued again from it (its raw copy is removed). One whose original
        has gone (delete, or Syncthing) has its raw copy put back where it arrived, so it
        arrives again like any new file. One whose name a different file has taken since
        stays where it is: nothing is overwritten."""
        job = self.job(req.get("job"))
        if job.kind != KIND_JOB:
            raise Refused("dry runs can't be retried; start another")
        if job.state not in JobState.FINISHED:
            raise Refused(f"{job.name} hasn't finished yet ({job.state})")
        cfg = self.cfg
        queued, put_back, stuck = [], [], []
        for jf in self.db.job_files.for_job(job.id):
            if jf.outcome != Outcome.UNPROCESSED:
                continue
            original = cfg.input_dir / jf.path
            leftover = cfg.unprocessed_dir / jf.final_path if jf.final_path else None
            row = self.db.files.get(jf.path)
            try:
                st: Optional[os.stat_result] = original.lstat()
            except FileNotFoundError:
                st = None
            if st is not None and st.st_ino == jf.inode and row is not None \
                    and row.inode == jf.inode and row.state != FileState.IN_JOB:
                with self.db.transaction():
                    self.db.files.set_state([row.id], FileState.WAITING)
                    self.db.job_files.decide(job.id, jf.path, Outcome.RETRIED, None,
                                             f"queued again by retry ({jf.reason})")
                if leftover is not None:
                    leftover.unlink(missing_ok=True)
                queued.append(jf.path)
            elif st is None and leftover is not None and leftover.is_file():
                # Record first: if we're cut off mid-move, the job doesn't claim a copy
                # it no longer has, and the file is in the input folder or still here.
                self.db.job_files.decide(job.id, jf.path, Outcome.RETRIED, None,
                                         f"put back in the input folder by retry ({jf.reason})")
                try:
                    fsops.move(leftover, original)
                except OSError as exc:
                    self.db.job_files.decide(job.id, jf.path, Outcome.UNPROCESSED,
                                             jf.final_path, jf.reason)
                    stuck.append(f"{jf.path} ({exc.strerror})")
                    continue
                put_back.append(jf.path)
            else:
                stuck.append(jf.path)
        folder = self.lifecycle.post.unprocessed_folder(job)
        if folder.is_dir():
            write_why(folder, job, self.db)
            fsops.remove_empty_dirs(folder, keep_root=False)
        if not queued and not put_back and not stuck:
            raise Refused(f"{job.name} has no leftovers to retry")
        done = []
        if queued:
            done.append(f"{len(queued)} queued again")
        if put_back:
            done.append(f"{len(put_back)} put back in {cfg.input_dir}")
        message = f"{job.name}: " + (", ".join(done) or "nothing retried")
        if stuck:
            message += (f"; {len(stuck)} can't be (a different file has its name in the input "
                        f"folder now) and stay in {folder}")
        return bool(queued or put_back), message, {"queued": queued, "put_back": put_back,
                                                   "stuck": stuck}

    def reset(self, req: inbox.Request) -> Answer:
        cfg = self.cfg
        mode = req.get("mode")
        if mode == "now":
            result = self.inventory.scan(as_handled=True)
            if result.errors:
                raise Refused(f"can't read all of {cfg.input_dir}: {result.errors[0]}")
            n = self.db.files.handle_all()
            self.db.state.set_reset(mode)
            return True, (f"{cfg.name} reset now: everything in {cfg.input_dir} counts as seen"
                          + (f" ({n} files that were waiting won't be processed)" if n else "")), {}
        self.db.files.forget()
        self.db.state.set_reset(mode)
        result = self.inventory.scan()
        return True, (f"{cfg.name} reset null: {result.arrived} files in {cfg.input_dir} are new "
                      f"and will be processed once it has been quiet for {cfg.quiet_seconds} "
                      "seconds"), {}

    def post(self, req: inbox.Request) -> Answer:
        job = self.job(req.get("job"))
        if job.kind != KIND_JOB:
            raise Refused("dry runs have no postprocess")
        if job.state not in JobState.FINISHED:
            raise Refused(f"{job.name} hasn't finished yet ({job.state})")
        active = self.db.jobs.active()
        if active:
            raise Refused(f"{self.cfg.name} is busy with {active.name}; try again when it's done")
        self.db.jobs.update(job.id, state=JobState.POST, post_index=0)
        return True, f"{job.name}: postprocess scripts will run again", {"job": job.name}

    def dry_run(self, req: inbox.Request) -> Answer:
        cfg = self.cfg
        source = Path(req.get("source") or cfg.input_dir)
        if not source.is_absolute():
            raise Refused(f"source must be an absolute path, not {source}")
        if not source.is_dir():
            raise Refused(f"{source} isn't a folder this hopper can see")
        if fsops.inside(source, cfg.workspace_dir):
            raise Refused("a dry run can't read hopper's own workspace")
        try:
            named = shlex.split(req.get("process")) if req.get("process") else None
        except ValueError as exc:
            raise Refused(f"process: {exc}") from None
        try:
            script = self.lifecycle.resolve(named)
        except scripts.ScriptError as exc:
            raise Refused(str(exc)) from None
        if not os.access(source, os.R_OK | os.X_OK):
            raise Refused(f"can't read {source}")
        job = self.db.jobs.create(KIND_DRY, cfg.name, state=JobState.QUEUED,
                                  process_script=script.name,
                                  process_args=json.dumps(list(script.args)) if script.args else None,
                                  source=str(source), file_limit=req.get("limit"))
        busy = self.db.jobs.active()
        when = f"after {busy.name}" if busy else "now"
        return True, f"{job.name} queued: {script.label} over {source}, starting {when}", \
            {"job": job.name}


class Refused(Exception):
    """A request that can't be carried out, and why."""
