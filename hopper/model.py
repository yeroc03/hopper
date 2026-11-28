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
    """A file in the input folder."""
    WAITING = "waiting"      # new: will go into the next job
    IN_JOB = "in_job"        # a job has it
    HANDLED = "handled"      # done with, or counted as seen by `reset now`
    GONE = "gone"            # no longer in the input folder


class JobState:
    QUEUED = "queued"               # dry runs: requested, waiting for the hopper to be free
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
    PROCESSED = "processed"        # placed in the output folder
    DUPLICATE = "duplicate"        # identical to a file already there: nothing placed
    UNPROCESSED = "unprocessed"    # raw, in the unprocessed folder: <unprocessed>/movies-0017
    TRASHED = "trashed"            # deleted from there by the built-in cleanup (or a script)
    CLEARED = "cleared"            # taken out of there by hand (moved or deleted): hopper noticed
    CONSUMED = "consumed"          # the process script made something new from it, then deleted it
    LOST = "lost"                  # had to be restored, but the original had left the input folder
    RETRIED = "retried"            # sent back to the queue by `hopper retry`; its leftover removed
    REVERTING = "reverting"        # being taken back out of the output folder by `hopper revert`:
    #                                final_path is where it's going (in the unprocessed folder),
    #                                reverted_from where it was. Once there, it's unprocessed.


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


def job_name(hopper: str, kind: str, number: int) -> str:
    """A job's name carries its hopper's: movies-0017, and dry runs movies-dry-0003."""
    if kind == KIND_DRY:
        return f"{hopper}-dry-{number:04d}"
    return f"{hopper}-{number:04d}"


def job_ref(text: str):
    """What a job is called by on the command line: (kind, number) for a bare number
    ("17", a real job) or "dry-3" (a dry run), else the full name as given."""
    text = text.strip()
    if text.isdigit():
        return KIND_JOB, int(text)
    head, _, number = text.partition("-")
    if head in (KIND_JOB, KIND_DRY) and number.isdigit():
        return head, int(number)
    if not text:
        raise ValueError("no job named")
    return text


class Row:
    @classmethod
    def from_row(cls, row: sqlite3.Row):
        names = {f.name for f in fields(cls)}
        return cls(**{k: row[k] for k in row.keys() if k in names})


@dataclass
class FileRow(Row):
    id: int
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
    name: str                             # movies-0017, movies-dry-0003
    kind: str
    number: int
    state: str
    attempt: int
    created_at: str
    process_script: Optional[str] = None
    process_args: Optional[str] = None    # JSON list
    script_sha256: Optional[str] = None   # the checksum of the process folder that ran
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
    def counts_dict(self) -> Dict[str, int]:
        return json.loads(self.counts) if self.counts else {}

    @property
    def args(self) -> List[str]:
        """The process script's own arguments."""
        return json.loads(self.process_args) if self.process_args else []

    @property
    def command(self) -> Optional[List[str]]:
        """The process script and its arguments, as named: ["copy", "*.mkv"]."""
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
    removed: Optional[str] = None         # when the built-in delete removed its original
    reverted: Optional[str] = None        # when revert took it out of the output folder
    reverted_from: Optional[str] = None   # where it was there (relative to the output folder)


@dataclass
class Extra(Row):
    job_id: int
    path: str
    outcome: str
    final_path: Optional[str] = None
    reason: Optional[str] = None
    inode: Optional[int] = None           # its identity as placed: how revert knows it's still ours
    gen: Optional[int] = None
    reverted: Optional[str] = None
    reverted_from: Optional[str] = None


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
    job: Optional[str] = None
    detail: Optional[str] = None


@dataclass
class StateRow(Row):
    """The hopper's own state: paused or not, what it's doing, when it was last reset."""
    paused: int
    status: str
    status_detail: Optional[str] = None
    seeded: int = 0
    reset_at: Optional[str] = None
    reset_mode: Optional[str] = None
