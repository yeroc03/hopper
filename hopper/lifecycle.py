"""Lifecycle: takes each job from start to finish, one step per call.

A real job::

    staging -> running -> publishing -> post -> done (or failed)

A dry run::

    queued -> staging -> running -> reporting -> done (or failed)

``advance`` moves a job on as far as it can without waiting: a running
script is polled, never waited for, so one pipeline's eight-hour encode
doesn't hold up another's. Each step records its state before it acts, so
after a restart ``recover`` knows where every job was and carries on:

- staging or running: the script was cut off. Tool containers left from it
  are removed, the folder is built again and the script runs again, up to
  max_attempts in all (a clean shutdown doesn't count as an attempt);
- publishing, reporting: carried on where it stopped (each step can run twice);
- post: the script that was cut off runs again, then the rest.

"Failed" means the process script didn't finish with exit code 0: nothing
was published, and the job's files are in its unprocessed folder, raw.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

from . import docker, fsops, jobs, scripts
from .alerts import Alerts
from .config import Config, Pipeline
from .db import Database
from .inventory import batch
from .model import KIND_DRY, KIND_JOB, FileState, Job, JobState
from .post import Post
from .publisher import Publisher
from .runner import Child, last_line
from .stager import Stager, gather

log = logging.getLogger("hopper")

SHUTDOWN = "interrupted by shutdown"
PROCESS = "process"


class Lifecycle:
    def __init__(self, config: Config, db: Database, alerts: Alerts,
                 clock: Callable[[], float], env: Optional[Dict[str, str]] = None):
        self.config = config
        self.settings = config.settings
        self.db = db
        self.alerts = alerts
        self.clock = clock
        self.base_env = dict(os.environ if env is None else env)
        self.stager = Stager(db, self.settings, alert=alerts.raise_)
        self.publisher = Publisher(db, self.settings)
        self.post = Post(db, self.settings)
        self.children: Dict[int, Child] = {}            # job id -> the script running for it
        self.post_running: Dict[int, Tuple[int, str]] = {}   # job id -> (post run id, script)
        self.stop_reasons: Dict[int, str] = {}
        self.skip_post: set = set()

    # -- helpers ------------------------------------------------------------------------------

    def reload(self, job: Job) -> Job:
        return self.db.jobs.get(job.id)

    def log_path(self, job: Job) -> Path:
        return self.settings.logs_dir / f"{job.name}.log"

    def label(self, job: Job) -> str:
        return docker.label(self.settings.instance, job.name)

    def only_pipeline(self) -> bool:
        return len(self.config.pipelines) == 1

    def env(self, job: Job, p: Pipeline, folder: Optional[jobs.Folder], **extra) -> Dict[str, str]:
        """The environment a script runs with: the container's, without hopper's own
        settings, plus what the script may want to know about its job."""
        env = {k: v for k, v in self.base_env.items() if not k.startswith("HOPPER_")}
        env.update({
            "HOPPER_INSTANCE": self.settings.instance,
            "HOPPER_PIPELINE": p.name,
            "HOPPER_JOB": job.name,
            "HOPPER_LABEL": self.label(job),
            "HOPPER_USER": f"{os.getuid()}:{os.getgid()}",
            "HOPPER_DRY_RUN": "1" if job.kind == KIND_DRY else "0",
        })
        if folder is not None:
            env["HOPPER_JOB_DIR"] = str(folder.root)
        env.update(extra)
        return env

    def script_dir(self, kind: str, name: Optional[str]) -> str:
        """Where a script's siblings are (it runs from a copy): for `source "$HOPPER_SCRIPT_DIR/_lib.sh"`."""
        mine = self.settings.scripts_dir / kind
        if name and not (mine / name).exists() and (self.settings.library_dir / kind / name).exists():
            return str(self.settings.library_dir / kind)
        return str(mine)

    def resolve(self, p: Pipeline, named=None) -> scripts.Script:
        """The process script to run: named (a dry run's choice), else the pipeline's."""
        return scripts.process_script(p.name, named or p.process_script, self.settings.scripts_dir,
                                      self.settings.library_dir, self.only_pipeline())

    # -- starting -----------------------------------------------------------------------------

    def dispatch(self, p: Pipeline, script: scripts.Script) -> Optional[Job]:
        """Start a real job with the files waiting longest (whole releases, up to max_files)."""
        chosen = batch(self.db.files.waiting(p.name), p.max_files)
        if not chosen:
            return None
        with self.db.transaction():
            job = self.db.jobs.create(KIND_JOB, p.name, process_script=script.name,
                                      process_args=_args_json(script),
                                      script_sha256=scripts.sha256(script.path))
            folder = self.stager.folder_for(job, p.scratch_dir)
            self.db.jobs.update(job.id, folder=str(folder.root))
            for f in chosen:
                self.db.job_files.add(job.id, f.path, f.inode, f.size, f.mtime_ns)
            self.db.files.set_state([f.id for f in chosen], FileState.IN_JOB, job.id)
            self.db.history.add("job started", p.name, job.name,
                                f"{len(chosen)} files, {script.label}")
        job = self.reload(job)
        self.launch(job, p, script, p.watch_dir)
        return self.reload(job)

    def start_dry(self, job: Job, p: Pipeline) -> None:
        """Start a queued dry run."""
        source = Path(job.source) if job.source else p.watch_dir
        try:
            script = self.resolve(p, job.command)
            entries = gather(source, self.settings.temp_patterns, job.file_limit)
        except (scripts.ScriptError, fsops.StagingError, OSError) as exc:
            self.fail_early(job, str(exc))
            return
        if not entries:
            self.fail_early(job, f"no files in {source}")
            return
        with self.db.transaction():
            folder = self.stager.folder_for(job, p.scratch_dir)
            self.db.jobs.update(job.id, state=JobState.STAGING, process_script=script.name,
                                process_args=_args_json(script),
                                script_sha256=scripts.sha256(script.path), folder=str(folder.root),
                                source=str(source))
            for e in entries:
                self.db.job_files.add(job.id, e.path, e.inode, e.size, e.mtime_ns)
            self.db.history.add("dry run started", p.name, job.name,
                                f"{len(entries)} files from {source}, {script.label}")
        self.launch(self.reload(job), p, script, source)

    def fail_early(self, job: Job, reason: str) -> None:
        self.db.jobs.update(job.id, state=JobState.FAILED, reason=reason,
                            finished_at=self.db.now())
        self.db.history.add("dry run failed" if job.kind == KIND_DRY else "job failed",
                            job.pipeline, job.name, reason)

    def launch(self, job: Job, p: Pipeline, script: scripts.Script, source: Path,
               restage: bool = False) -> None:
        """Build the job folder and start the process script in it."""
        folder = jobs.Folder(Path(job.folder))
        real = job.kind == KIND_JOB
        self.db.jobs.update(job.id, state=JobState.STAGING)
        try:
            build = self.stager.restage if restage else self.stager.stage
            staged, _copies = build(job, folder, source, script, pipeline_files=real)
        except (fsops.StagingError, OSError) as exc:
            self.db.jobs.update(job.id, reason=f"staging failed: {exc}", exit_code=None,
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            self.db.history.add("staging failed", p.name, job.name, str(exc))
            return
        if not self.db.job_files.for_job(job.id):
            folder.remove()
            self.db.jobs.update(job.id, state=JobState.DONE, folder=None, finished_at=self.db.now(),
                                reason="nothing left to do: every file changed or left first")
            self.db.history.add("job empty", p.name, job.name, "every file changed or left first")
            return
        if staged == 0:
            self.db.jobs.update(job.id, reason="nothing left to run the script on", exit_code=None,
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            return
        script_copy = folder.control / script.name
        env = self.env(job, p, folder,
                       HOPPER_SCRIPT_DIR=self.script_dir(scripts.PROCESS, script.name))
        args = [str(folder.input), str(folder.output), *script.args]
        child = Child(scripts.argv(script_copy, args), folder.root, env, self.log_path(job),
                      p.process_timeout_minutes * 60, self.clock)
        child.start(header=f"== {self.db.now()} {job.name} ({p.name}): {script.name} "
                           f"{' '.join(args)}  [attempt {job.attempt}]")
        self.children[job.id] = child
        self.db.jobs.update(job.id, state=JobState.RUNNING, started_at=self.db.now(),
                            progress=None)

    # -- moving on ----------------------------------------------------------------------------

    def advance(self, job: Job, p: Pipeline) -> None:
        """Take a job as far as it can go without waiting."""
        for _ in range(100):                # each pass either moves the job on or returns
            before = (job.state, job.post_index)
            if job.state == JobState.QUEUED:
                self.start_dry(job, p)
            elif job.state == JobState.STAGING:     # only if staging broke off with an error
                self.rerun(job, p)
            elif job.state == JobState.RUNNING:
                self.poll_process(job, p)
            elif job.state == JobState.PUBLISHING:
                self.publish(job, p)
            elif job.state == JobState.REPORTING:
                self.report(job, p)
            elif job.state == JobState.POST:
                self.post_step(job, p)
            job = self.reload(job)
            if job.state in JobState.FINISHED or (job.state, job.post_index) == before:
                return

    def poll_process(self, job: Job, p: Pipeline) -> None:
        child = self.children.get(job.id)
        if child is None:              # lost track (shouldn't happen: recover() restarts these)
            self.rerun(job, p)
            return
        progress = jobs.Folder(Path(job.folder)).read_progress() if job.folder else None
        if progress != job.progress:
            self.db.jobs.update(job.id, progress=progress)
        code = child.poll()
        if code is None:
            return
        del self.children[job.id]
        docker.remove_labelled(self.label(job))
        script = job.process_script
        if child.timed_out:
            reason = f"{script} timed out after {p.process_timeout_minutes} minutes"
        elif child.stopped:
            reason = self.stop_reasons.pop(job.id, f"{script} was stopped")
        elif code != 0:
            words = last_line(self.log_path(job))
            reason = f"{script} exited with {code}" + (f": {words}" if words else "")
        else:
            reason = None
        if child.stopped and code == 0:
            code = -15
        child.log(f"== {self.db.now()} {script} finished: exit code {code}"
                  + (f" ({reason})" if reason else ""))
        self.db.jobs.update(job.id, exit_code=code, reason=reason,
                            state=JobState.PUBLISHING if job.kind == KIND_JOB else JobState.REPORTING)
        self.db.history.add("script finished", p.name, job.name,
                            reason or f"{script} exited with 0")

    def publish(self, job: Job, p: Pipeline) -> None:
        counts = self.publisher.finish(job, p)
        self.post.write_changes(job)                # kept with the record, postprocess or not
        self.db.jobs.update(job.id, state=JobState.POST, post_index=0)
        self.db.history.add("published", p.name, job.name, _counts_text(counts))

    def report(self, job: Job, p: Pipeline) -> None:
        path = self.publisher.report(job, p)
        job = self.reload(job)
        self.db.jobs.update(job.id, state=JobState.DONE if job.ok else JobState.FAILED,
                            finished_at=self.db.now())
        self.db.history.add("dry run reported", p.name, job.name,
                            f"{_counts_text(job.counts_dict)}; report: {path}")

    def post_entries(self, p: Pipeline) -> List[Union[scripts.Script, scripts.Missing]]:
        return scripts.postprocess_scripts(p.postprocess_scripts, self.settings.scripts_dir,
                                           self.settings.library_dir)

    def post_step(self, job: Job, p: Pipeline) -> None:
        child = self.children.get(job.id)
        if child is not None:
            code = child.poll()
            if code is None:
                return
            self.finish_post(job, p, child, code)
            return
        entries = [] if job.id in self.skip_post else self.post_entries(p)
        if job.post_index >= len(entries):
            self.finalize(job, p)
            return
        entry = entries[job.post_index]
        if isinstance(entry, scripts.Missing):
            run_id = self.db.post_runs.start(job.id, job.post_index, entry.name)
            self.db.post_runs.finish(run_id, None, entry.message)
            self.alerts.raise_(f"post:{p.name}:{entry.name}", f"{p.name}: postprocess script missing",
                               entry.message)
            self.db.jobs.update(job.id, post_index=job.post_index + 1)
            return
        self.alerts.clear(f"post:{p.name}:{entry.name}")
        args = self.post.arguments(job, p) + list(entry.args)
        env = self.env(job, p, None, HOPPER_RESULT="ok" if job.ok else "failed",
                       HOPPER_REASON=job.reason or "", HOPPER_SCRIPT_DIR=str(entry.path.parent))
        cwd = self.settings.data_dir
        child = Child(scripts.argv(entry.path, args), cwd, env, self.log_path(job),
                      p.postprocess_timeout_seconds, self.clock)
        child.start(header=f"== {self.db.now()} {job.name} postprocess: {entry.label}")
        run_id = self.db.post_runs.start(job.id, job.post_index, entry.label)
        self.children[job.id] = child
        self.post_running[job.id] = (run_id, entry.name)

    def finish_post(self, job: Job, p: Pipeline, child: Child, code: int) -> None:
        del self.children[job.id]
        run_id, name = self.post_running.pop(job.id)
        docker.remove_labelled(self.label(job))
        if child.timed_out:
            reason = f"timed out after {p.postprocess_timeout_seconds} seconds"
        elif child.stopped:
            reason = self.stop_reasons.pop(job.id, "stopped")
        elif code != 0:
            reason = last_line(self.log_path(job)) or None
        else:
            reason = None
        child.log(f"== {self.db.now()} {name} finished: exit code {code}")
        self.db.post_runs.finish(run_id, code, reason)
        self.post.after(job, p, name)
        if code != 0:
            self.db.history.add("postprocess failed", p.name, job.name,
                                f"{name}: exit code {code}" + (f": {reason}" if reason else ""))
        self.db.jobs.update(job.id, post_index=job.post_index + 1)

    def finalize(self, job: Job, p: Pipeline) -> None:
        self.skip_post.discard(job.id)
        state = JobState.DONE if job.ok else JobState.FAILED
        self.db.jobs.update(job.id, state=state, finished_at=self.db.now())
        self.db.history.add("job done" if job.ok else "job failed", p.name, job.name,
                            job.reason or _counts_text(job.counts_dict))

    # -- stopping and recovering ---------------------------------------------------------------

    def stop(self, job: Job, reason: str) -> str:
        """Stop a job's running script. Returns what happened, in words."""
        child = self.children.get(job.id)
        if job.state == JobState.QUEUED:
            self.fail_early(job, reason)
            return f"{job.name} cancelled"
        if child is None:
            return f"{job.name} has no script running ({job.state}); it'll finish by itself"
        self.stop_reasons[job.id] = reason
        if job.state == JobState.POST:
            self.skip_post.add(job.id)
        child.stop()
        docker.remove_labelled(self.label(job))
        return f"stopped {job.name}"

    def rerun(self, job: Job, p: Pipeline, clean: bool = False) -> None:
        """Run an interrupted job's script again, from a fresh folder, if attempts are left."""
        docker.remove_labelled(self.label(job))
        attempt = job.attempt + (0 if clean else 1)
        real = job.kind == KIND_JOB
        if attempt > self.settings.max_attempts:
            reason = f"interrupted {job.attempt} times; giving up"
            self.db.jobs.update(job.id, attempt=job.attempt, reason=reason, exit_code=None,
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            self.db.history.add("gave up", p.name, job.name, reason)
            return
        self.db.jobs.update(job.id, attempt=attempt, reason=None, exit_code=None)
        job = self.reload(job)
        folder = jobs.Folder(Path(job.folder)) if job.folder else None
        copy = folder.control / job.process_script if folder and job.process_script else None
        try:
            if copy is not None and copy.is_file():
                script = scripts.Script(copy.name, copy, tuple(job.args))
            else:
                script = self.resolve(p, job.command if job.kind == KIND_DRY else None)
        except scripts.ScriptError as exc:
            self.db.jobs.update(job.id, reason=f"can't run again: {exc}",
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            return
        if folder is None:
            folder = self.stager.folder_for(job, p.scratch_dir)
            self.db.jobs.update(job.id, folder=str(folder.root))
            job = self.reload(job)
        self.db.history.add("running again", p.name, job.name,
                            f"attempt {attempt} of {self.settings.max_attempts}")
        source = Path(job.source) if job.source else p.watch_dir
        self.launch(job, p, script, source, restage=True)

    def recover(self, p: Pipeline) -> None:
        """After a restart: pick up this pipeline's unfinished jobs."""
        for job in self.db.jobs.recent(pipeline=p.name, limit=1000):
            if job.state not in JobState.ACTIVE:
                continue
            if job.state in (JobState.STAGING, JobState.RUNNING):
                self.rerun(job, p, clean=job.reason == SHUTDOWN)
            elif job.state == JobState.POST:
                for run in self.db.post_runs.for_job(job.id):
                    if run.finished_at is None:
                        self.db.post_runs.finish(run.id, None, "interrupted")

    def shutdown(self) -> None:
        """Stop every running script before the container stops; their jobs rerun on start."""
        for job_id, child in list(self.children.items()):
            job = self.db.jobs.get(job_id)
            if job.state == JobState.RUNNING:
                self.db.jobs.update(job.id, reason=SHUTDOWN)
            elif job.id in self.post_running:
                run_id, _name = self.post_running.pop(job.id)
                self.db.post_runs.finish(run_id, None, SHUTDOWN)
            child.stop()
            docker.remove_labelled(self.label(job))
            del self.children[job_id]


def _args_json(script: scripts.Script) -> Optional[str]:
    return json.dumps(list(script.args)) if script.args else None


def _counts_text(counts: Dict[str, int]) -> str:
    return ", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "no files"
