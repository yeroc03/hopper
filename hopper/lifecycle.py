"""Lifecycle: takes each job from start to finish, one step per call.

A real job::

    staging -> running -> publishing -> post -> done (or failed)

A dry run::

    queued -> staging -> running -> reporting -> done (or failed)

``advance`` moves a job on as far as it can without waiting: a running
script is polled, never waited for, so the manager keeps answering requests
and scanning while an eight-hour encode runs. Each step records its state
before it acts, so
after a restart ``recover`` knows where every job was and carries on:

- staging or running: the script was cut off. Tool containers left from it
  are removed, the folder is built again and the script runs again, up to
  max_attempts in all (a clean shutdown doesn't count as an attempt);
- publishing, reporting: carried on where it stopped (each step can run twice);
- post: the script that was cut off runs again, then the rest.

A named postprocess step is looked for in /postprocess, then in the job's
copy of its module's own ``postprocess/`` folder, then in hopper's library
(see "the module's own steps" below).

"Failed" means the process script didn't finish with exit code 0: nothing
was published, and the job's files are in its unprocessed folder, raw.

The process script runs as ``SCRIPT INPUT OUTPUT [args]``, from the job's
own copy of its module. With ``HOPPER_PROCESS: none`` nothing runs: the job
is staged as usual and goes straight on to publishing, which sets every
file aside, raw.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import builtins, docker, fsops, jobs, repo, scripts
from .revert import Reverter
from .alerts import Alerts
from .config import Config
from .db import Database
from .inventory import batch
from .model import KIND_DRY, KIND_JOB, FileState, Job, JobState
from .post import Post
from .publisher import Publisher
from .runner import Child, last_line
from .stager import Stager, gather

log = logging.getLogger("hopper")

SHUTDOWN = "interrupted by shutdown"
STEPS = "steps"                  # data/steps/<job>: its module's own steps, kept for postprocess
PROCESS = "process"


class Lifecycle:
    def __init__(self, cfg: Config, db: Database, alerts: Alerts,
                 clock: Callable[[], float], env: Optional[Dict[str, str]] = None,
                 hopper_id: str = "hopper"):
        self.cfg = cfg
        self.db = db
        self.alerts = alerts
        self.clock = clock
        self.hopper_id = hopper_id
        self.base_env = dict(os.environ if env is None else env)
        self.stager = Stager(db, cfg, alert=alerts.raise_)
        self.publisher = Publisher(db, cfg)
        self.post = Post(db, cfg)
        self.reverter = Reverter(db, cfg, self.post)
        self.builtins = builtins.Builtins(db, cfg, self.base_env, alert=alerts.raise_)
        self.children: Dict[int, Child] = {}            # job id -> the script running for it
        self.post_running: Dict[int, Tuple[int, str]] = {}   # job id -> (post run id, script)
        self.stop_reasons: Dict[int, str] = {}
        self.skip_post: set = set()

    # -- helpers ------------------------------------------------------------------------------

    def reload(self, job: Job) -> Job:
        return self.db.jobs.get(job.id)

    def log_path(self, job: Job) -> Path:
        return self.cfg.logs_dir / f"{job.name}.log"

    def label(self, job: Job) -> str:
        return docker.label(self.hopper_id, job.name)

    def note(self, job: Job, text: str) -> None:
        """A line in the job's log, for what hopper does itself (no script writes it)."""
        path = self.log_path(job)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as fh:
            fh.write(f"== {self.db.now()} {job.name} {text}\n")

    def env(self, job: Job, folder: Optional[jobs.Folder], **extra) -> Dict[str, str]:
        """The environment a script runs with: the container's, without hopper's own
        settings, plus what the script may want to know about its job."""
        env = {k: v for k, v in self.base_env.items() if not k.startswith("HOPPER_")}
        env.update({
            "HOPPER_ENABLED": "1",
            "HOPPER_NAME": self.cfg.name,
            "HOPPER_JOB": job.name,
            "HOPPER_LABEL": self.label(job),
            "HOPPER_CONTAINER": f"hopper-{job.name}",
            "HOPPER_USER": f"{os.getuid()}:{os.getgid()}",
            "HOPPER_WORKSPACE": str(self.cfg.workspace_dir),
            "HOPPER_LIBRARY_DIR": str(self.cfg.library_dir),
            "HOPPER_DRY_RUN": "1" if job.kind == KIND_DRY else "0",
        })
        if folder is not None:
            env["HOPPER_JOB_DIR"] = str(folder.root)
            env["TMPDIR"] = str(folder.tmp)
        env.update(extra)
        return env

    def resolve(self, named=None) -> scripts.Script:
        """What to run: named (a dry run's choice), else the hopper's."""
        return scripts.find_process(named or self.cfg.process, repo.module_dir(self.cfg),
                                    self.cfg.library_dir)

    # -- starting -----------------------------------------------------------------------------

    def dispatch(self, script: scripts.Script) -> Optional[Job]:
        """Start a real job with the files waiting longest (whole releases, up to max_files)."""
        chosen = batch(self.db.files.waiting(), self.cfg.max_files)
        if not chosen:
            return None
        with self.db.transaction():
            job = self.db.jobs.create(KIND_JOB, self.cfg.name, process_script=script.name,
                                      process_args=_args_json(script),
                                      script_sha256=scripts.checksum(script.folder))
            folder = self.stager.folder_for(job)
            self.db.jobs.update(job.id, folder=str(folder.root))
            for f in chosen:
                self.db.job_files.add(job.id, f.path, f.inode, f.size, f.mtime_ns)
            self.db.files.set_state([f.id for f in chosen], FileState.IN_JOB, job.id)
            files = "1 file" if len(chosen) == 1 else f"{len(chosen)} files"
            self.db.history.add("job started", job.name, f"{files}, {_label(script)}")
        job = self.reload(job)
        self.launch(job, script, self.cfg.input_dir)
        return self.reload(job)

    def start_dry(self, job: Job) -> None:
        """Start a queued dry run."""
        source = Path(job.source) if job.source else self.cfg.input_dir
        try:
            script = self.resolve(job.command)
            entries = gather(source, self.cfg.temp_patterns, job.file_limit)
        except (scripts.ScriptError, fsops.StagingError, OSError) as exc:
            self.fail_early(job, str(exc))
            return
        if not entries:
            self.fail_early(job, f"no files in {source}")
            return
        with self.db.transaction():
            folder = self.stager.folder_for(job)
            self.db.jobs.update(job.id, state=JobState.STAGING, process_script=script.name,
                                process_args=_args_json(script),
                                script_sha256=scripts.checksum(script.folder),
                                folder=str(folder.root), source=str(source))
            for e in entries:
                self.db.job_files.add(job.id, e.path, e.inode, e.size, e.mtime_ns)
            self.db.history.add("dry run started", job.name,
                                f"{len(entries)} files from {source}, {_label(script)}")
        self.launch(self.reload(job), script, source)

    def fail_early(self, job: Job, reason: str) -> None:
        self.db.jobs.update(job.id, state=JobState.FAILED, reason=reason,
                            finished_at=self.db.now())
        self.db.history.add("dry run failed" if job.kind == KIND_DRY else "job failed",
                            job.name, reason)

    def launch(self, job: Job, script: scripts.Script, source: Path,
               restage: bool = False) -> None:
        """Build the job folder and start the process script in it."""
        folder = jobs.Folder(Path(job.folder))
        real = job.kind == KIND_JOB
        self.db.jobs.update(job.id, state=JobState.STAGING)
        try:
            build = self.stager.restage if restage else self.stager.stage
            staged, _copies = build(job, folder, source, script, tracked=real)
        except (fsops.StagingError, OSError) as exc:
            self.db.jobs.update(job.id, reason=f"staging failed: {exc}", exit_code=None,
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            self.db.history.add("staging failed", job.name, str(exc))
            return
        if not self.db.job_files.for_job(job.id):
            folder.remove()
            self.db.jobs.update(job.id, state=JobState.DONE, folder=None, finished_at=self.db.now(),
                                reason="nothing left to do: every file changed or left first")
            self.db.history.add("job empty", job.name, "every file changed or left first")
            return
        if staged == 0:
            self.db.jobs.update(job.id, reason="nothing left to run the script on", exit_code=None,
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            return
        if script.is_none:                  # HOPPER_PROCESS none: every file is set aside
            self.note(job, f"none: nothing runs; {staged} files will be kept raw")
            self.db.jobs.update(job.id, exit_code=0, started_at=self.db.now(),
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            return
        entry = folder.module / script.name
        env = self.env(job, folder, HOPPER_SCRIPT_DIR=str(folder.module))
        command = scripts.argv(entry, [str(folder.input), str(folder.output), *script.args])
        child = Child(command, folder.root, env, self.log_path(job),
                      self.cfg.process_timeout_minutes * 60, self.clock)
        child.start(header=f"== {self.db.now()} {job.name}: {script.label} "
                           f"(attempt {job.attempt})")
        self.children[job.id] = child
        self.db.jobs.update(job.id, state=JobState.RUNNING, started_at=self.db.now(),
                            progress=None)

    # -- moving on ----------------------------------------------------------------------------

    def advance(self, job: Job) -> None:
        """Take a job as far as it can go without waiting."""
        for _ in range(100):                # each pass either moves the job on or returns
            before = (job.state, job.post_index)
            if job.state == JobState.QUEUED:
                self.start_dry(job)
            elif job.state == JobState.STAGING:     # only if staging broke off with an error
                self.rerun(job)
            elif job.state == JobState.RUNNING:
                self.poll_process(job)
            elif job.state == JobState.PUBLISHING:
                self.publish(job)
            elif job.state == JobState.REPORTING:
                self.report(job)
            elif job.state == JobState.POST:
                self.post_step(job)
            job = self.reload(job)
            if job.state in JobState.FINISHED or (job.state, job.post_index) == before:
                return

    def poll_process(self, job: Job) -> None:
        child = self.children.get(job.id)
        if child is None:              # lost track (shouldn't happen: recover() restarts these)
            self.rerun(job)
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
            reason = f"{script} timed out after {self.cfg.process_timeout_minutes} minutes"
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
        self.db.history.add("script finished", job.name, reason or f"{script} exited with 0")

    def publish(self, job: Job) -> None:
        self.keep_steps(job)                        # before publishing removes the job folder
        counts = self.publisher.finish(job)
        self.post.write_changes(job)                # kept with the record, postprocess or not
        self.db.jobs.update(job.id, state=JobState.POST, post_index=0)
        self.db.history.add("published", job.name, _counts_text(counts))

    def report(self, job: Job) -> None:
        path = self.publisher.report(job)
        job = self.reload(job)
        self.db.jobs.update(job.id, state=JobState.DONE if job.ok else JobState.FAILED,
                            finished_at=self.db.now())
        self.db.history.add("dry run reported", job.name,
                            f"{_counts_text(job.counts_dict)}; report: {path}")

    def post_entries(self, job: Optional[Job] = None) -> List[scripts.Step]:
        return scripts.postprocess_steps(self.cfg.postprocess, self.cfg.postprocess_dir,
                                         self.cfg.library_dir, self.step_module(job))

    # -- the module's own steps ------------------------------------------------------------------
    #
    # A module can carry postprocess steps in its postprocess/ folder (hopper-ebooks's
    # calibre-add). A job runs them from its own copy of the module, so they're the same
    # code as the process that ran, even if the module moves on (a new pin, a restart, an
    # edit to a mounted clone) before postprocess. The job folder, and the copy with it, is
    # removed at the end of publishing, so the copy's postprocess/ is kept first, in
    # data/steps/<job>/postprocess, until the job is done. A job without it (published
    # before this, or postprocessed again later with `post`) uses the module as it is now.

    def steps_dir(self, job: Job) -> Path:
        return self.cfg.data_dir / STEPS / job.name

    def keep_steps(self, job: Job) -> None:
        """Keep the job's copy of its module's postprocess/ past publishing. Every step can
        run twice: a copy already kept stays, and a half-made one is made again."""
        kept = self.steps_dir(job)
        if kept.exists() or not job.folder:
            return
        source = jobs.Folder(Path(job.folder)).module / scripts.POSTPROCESS
        if not source.is_dir():
            return
        tmp = kept.with_name(kept.name + ".tmp")
        fsops.remove_tree(tmp)
        shutil.copytree(source, tmp / scripts.POSTPROCESS, symlinks=True)
        os.rename(tmp, kept)

    def step_module(self, job: Optional[Job]) -> Optional[Path]:
        """The module whose postprocess/ named steps are looked for in: the job's kept copy,
        else the module as it is now."""
        if job is not None and self.steps_dir(job).is_dir():
            return self.steps_dir(job)
        return repo.module_dir(self.cfg)

    def post_step(self, job: Job) -> None:
        child = self.children.get(job.id)
        if child is not None:
            code = child.poll()
            if code is None:
                return
            self.finish_post(job, child, code)
            return
        entries = [] if job.id in self.skip_post else self.post_entries(job)
        if job.post_index >= len(entries):
            self.finalize(job)
            return
        entry = entries[job.post_index]
        if isinstance(entry, scripts.Missing):
            run_id = self.db.post_runs.start(job.id, job.post_index, entry.name)
            self.db.post_runs.finish(run_id, None, entry.message)
            self.alerts.raise_(f"post:{entry.name}", f"{self.cfg.name}: postprocess script missing",
                               entry.message)
            self.db.jobs.update(job.id, post_index=job.post_index + 1)
            return
        if isinstance(entry, scripts.Builtin):
            self.builtin_step(job, entry)
            return
        self.alerts.clear(f"post:{entry.name}")
        args = self.post.arguments(job) + list(entry.args)
        env = self.env(job, None, HOPPER_RESULT="ok" if job.ok else "failed",
                       HOPPER_REASON=job.reason or "", HOPPER_SCRIPT_DIR=str(entry.path.parent))
        cwd = self.cfg.data_dir
        child = Child(scripts.argv(entry.path, args), cwd, env, self.log_path(job),
                      self.cfg.postprocess_timeout_seconds, self.clock)
        child.start(header=f"== {self.db.now()} {job.name} postprocess: {entry.label}")
        run_id = self.db.post_runs.start(job.id, job.post_index, entry.label)
        self.children[job.id] = child
        self.post_running[job.id] = (run_id, entry.name)

    def builtin_step(self, job: Job, step: scripts.Builtin) -> None:
        """A built-in postprocess step: done here and now (they're quick)."""
        run_id = self.db.post_runs.start(job.id, job.post_index, step.label)
        try:
            message = self.builtins.run(job, step.name, step.args)
            code = 0
        except builtins.BuiltinError as exc:
            message, code = str(exc), 1
            self.db.history.add("postprocess failed", job.name, f"{step.label}: {message}")
        except OSError as exc:
            message, code = f"{exc.strerror}: {exc.filename}", 1
            self.db.history.add("postprocess failed", job.name, f"{step.label}: {message}")
        self.note(job, f"postprocess: {step.label} (built in): {message}")
        self.db.post_runs.finish(run_id, code, message)
        self.post.after(job, step.name)
        self.db.jobs.update(job.id, post_index=job.post_index + 1)

    def finish_post(self, job: Job, child: Child, code: int) -> None:
        del self.children[job.id]
        run_id, name = self.post_running.pop(job.id)
        docker.remove_labelled(self.label(job))
        if child.timed_out:
            reason = f"timed out after {self.cfg.postprocess_timeout_seconds} seconds"
        elif child.stopped:
            reason = self.stop_reasons.pop(job.id, "stopped")
        elif code != 0:
            reason = last_line(self.log_path(job)) or None
        else:
            reason = None
        child.log(f"== {self.db.now()} {name} finished: exit code {code}")
        self.db.post_runs.finish(run_id, code, reason)
        self.post.after(job, name)
        if code != 0:
            self.db.history.add("postprocess failed", job.name,
                                f"{name}: exit code {code}" + (f": {reason}" if reason else ""))
        self.db.jobs.update(job.id, post_index=job.post_index + 1)

    def finalize(self, job: Job) -> None:
        self.skip_post.discard(job.id)
        fsops.remove_tree(self.steps_dir(job))
        state = JobState.DONE if job.ok else JobState.FAILED
        self.db.jobs.update(job.id, state=state, finished_at=self.db.now())
        self.db.history.add("job done" if job.ok else "job failed", job.name,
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

    def rerun(self, job: Job, clean: bool = False) -> None:
        """Run an interrupted job's script again, from a fresh folder, if attempts are left."""
        docker.remove_labelled(self.label(job))
        attempt = job.attempt + (0 if clean else 1)
        real = job.kind == KIND_JOB
        if attempt > self.cfg.max_attempts:
            reason = f"interrupted {job.attempt} times; giving up"
            self.db.jobs.update(job.id, attempt=job.attempt, reason=reason, exit_code=None,
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            self.db.history.add("gave up", job.name, reason)
            return
        self.db.jobs.update(job.id, attempt=attempt, reason=None, exit_code=None)
        job = self.reload(job)
        folder = jobs.Folder(Path(job.folder)) if job.folder else None
        copy = folder.module / job.process_script if folder and job.process_script else None
        try:
            if copy is not None and copy.is_file():
                script = scripts.Script(copy.name, copy, tuple(job.args))
            else:
                script = self.resolve(job.command)
        except scripts.ScriptError as exc:
            self.db.jobs.update(job.id, reason=f"can't run again: {exc}",
                                state=JobState.PUBLISHING if real else JobState.REPORTING)
            return
        if folder is None:
            folder = self.stager.folder_for(job)
            self.db.jobs.update(job.id, folder=str(folder.root))
            job = self.reload(job)
        self.db.history.add("running again", job.name,
                            f"attempt {attempt} of {self.cfg.max_attempts}")
        source = Path(job.source) if job.source else self.cfg.input_dir
        self.launch(job, script, source, restage=True)

    def recover(self) -> None:
        """After a restart: pick up the unfinished jobs."""
        for job in self.db.jobs.recent(limit=1000):
            if job.state not in JobState.ACTIVE:
                continue
            if job.state in (JobState.STAGING, JobState.RUNNING):
                self.rerun(job, clean=job.reason == SHUTDOWN)
            elif job.state == JobState.POST:
                for run in self.db.post_runs.for_job(job.id):
                    if run.finished_at is None:
                        self.db.post_runs.finish(run.id, None, "interrupted")
        for job in self.db.jobs.reverting():        # a revert cut off: finish it
            self.reverter.resume(job)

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


def _label(script: scripts.Script) -> str:
    """The script as the history shows it: with the module's commit when it's a git
    clone (process.sh at 3f9c2a1+dirty), so every job says which code it ran."""
    commit = None if script.from_library else repo.describe(script.folder)
    return f"{script.label} at {commit}" if commit else script.label


def _args_json(script: scripts.Script) -> Optional[str]:
    return json.dumps(list(script.args)) if script.args else None


def _counts_text(counts: Dict[str, int]) -> str:
    return ", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "no files"
