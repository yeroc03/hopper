"""The things hopper keeps track of, as plain data, and the words for their states.

These are what the database rows become in Python. ``hopper.view`` turns
them into JSON for the CLI and the web UI.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, fields
from typing import Dict, List, Optional


class FileState:
    """A file in a watch folder."""
    WAITING = "waiting"      # new: will go into the next job
    IN_JOB = "in_job"        # a job has it
    HANDLED = "handled"      # done with, or counted as seen by `reset now`
    GONE = "gone"            # no longer in the watch folder


class JobState:
    QUEUED = "queued"               # dry runs: requested, waiting for the pipeline to be free
    STAGING = "staging"
    RUNNING = "running"
    PUBLISHING = "publishing"       # real jobs: placing output/ and the leftovers
    REPORTING = "reporting"         # dry runs: writing the report
    POST = "post"                   # running postprocess scripts
    DONE = "done"
    FAILED = "failed"

    ACTIVE = (STAGING, RUNNING, PUBLISHING, REPORTING, POST)
    FINISHED = (DONE, FAILED)


class Outcome:
    """What a job did with one input file."""
    PROCESSED = "processed"        # published to processed_dir
    DUPLICATE = "duplicate"        # identical to a file already there: nothing placed
    UNPROCESSED = "unprocessed"    # raw, in unprocessed_dir/job-NNNN
    TRASHED = "trashed"            # deleted from there by a postprocess script
    CONSUMED = "consumed"          # the process script made something new from it, then deleted it
    LOST = "lost"                  # had to be restored, but the original had left the watch folder
    RETRIED = "retried"            # sent back to the queue by `hopper retry`; its leftover removed

    FINAL = (PROCESSED, DUPLICATE, UNPROCESSED, TRASHED, CONSUMED, LOST, RETRIED)


class DryStatus:
    """What a dry run would do with a file."""
    PROCESS = "process"        # would be published under a new or the same name
    UNCHANGED = "unchanged"    # would land exactly where it already is
    DUPLICATE = "duplicate"
    CLASH = "clash"            # the name is taken by a different file
    UNPROCESSED = "unprocessed"
    CONSUMED = "consumed"
    EXTRA = "extra"            # a new file the script made


KIND_JOB = "job"
KIND_DRY = "dry"


def job_name(kind: str, number: int) -> str:
    return f"{kind}-{number:04d}"


def parse_job_name(name: str):
    """'job-0017' -> ('job', 17); a bare '17' means a real job."""
    text = name.strip()
    if text.isdigit():
        return KIND_JOB, int(text)
    kind, _, number = text.partition("-")
    if kind in (KIND_JOB, KIND_DRY) and number.isdigit():
        return kind, int(number)
    raise ValueError(f"not a job name: {name!r} (expected job-0017, dry-0003 or 17)")


class Row:
    @classmethod
    def from_row(cls, row: sqlite3.Row):
        names = {f.name for f in fields(cls)}
        return cls(**{k: row[k] for k in row.keys() if k in names})


@dataclass
class FileRow(Row):
    id: int
    pipeline: str
    path: str
    inode: int
    size: int
    mtime_ns: int
    state: str
    first_seen: str
    last_change: str
    job_id: Optional[int] = None


@dataclass
class Job(Row):
    id: int
    kind: str
    number: int
    pipeline: str
    state: str
    attempt: int
    created_at: str
    process_script: Optional[str] = None
    process_args: Optional[str] = None    # JSON list
    script_sha256: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    exit_code: Optional[int] = None
    reason: Optional[str] = None
    progress: Optional[str] = None
    folder: Optional[str] = None          # the job folder, while it exists
    post_index: int = 0
    counts: Optional[str] = None
    source: Optional[str] = None          # dry runs: the folder read
    file_limit: Optional[int] = None      # dry runs: at most this many files
    report: Optional[str] = None          # dry runs: path of the report

    @property
    def name(self) -> str:
        return job_name(self.kind, self.number)

    @property
    def counts_dict(self) -> Dict[str, int]:
        return json.loads(self.counts) if self.counts else {}

    @property
    def args(self) -> List[str]:
        """The process script's own arguments."""
        return json.loads(self.process_args) if self.process_args else []

    @property
    def command(self) -> Optional[List[str]]:
        """The process script and its arguments, as named: ["suffix.sh", "_%Y%m%d"]."""
        return [self.process_script, *self.args] if self.process_script else None

    @property
    def script_label(self) -> str:
        return " ".join(self.command or ["the process script"])

    @property
    def ok(self) -> bool:
        """The process script finished with exit code 0."""
        return self.exit_code == 0


@dataclass
class JobFile(Row):
    job_id: int
    path: str
    inode: int
    size: int
    mtime_ns: int
    staged_inode: Optional[int] = None
    staged_gen: Optional[int] = None
    outcome: Optional[str] = None
    final_path: Optional[str] = None
    reason: Optional[str] = None


@dataclass
class Extra(Row):
    job_id: int
    path: str
    outcome: str
    final_path: Optional[str] = None
    reason: Optional[str] = None


@dataclass
class PostRun(Row):
    id: int
    job_id: int
    position: int
    script: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    exit_code: Optional[int] = None
    reason: Optional[str] = None


@dataclass
class Event(Row):
    id: int
    at: str
    event: str
    pipeline: Optional[str] = None
    job: Optional[str] = None
    detail: Optional[str] = None


@dataclass
class PipelineRow(Row):
    name: str
    paused: int
    status: str
    status_detail: Optional[str] = None
    seeded: int = 0
    reset_at: Optional[str] = None
    reset_mode: Optional[str] = None
