"""The things hopper keeps track of, as plain data, and the words for their states.

These are what the database rows become in Python. ``hopper.view`` turns
them into JSON for the CLI and the web UI.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from typing import Any, Dict, List, Optional, Tuple

from .spec import contract, resolved


class FileState:
    """A file in the input folder."""
    WAITING = "waiting"      # new: will go into the next job
    IN_JOB = "in_job"        # a job has it
    HANDLED = "handled"      # done with, or counted as seen by `reset now`
    GONE = "gone"            # no longer in the input folder (or `reset all` forgot it)
    DRY = "dry"              # a dry run read it, wherever it was: nothing to do with the input folder

    HERE = (WAITING, IN_JOB, HANDLED)       # at its path in the input folder now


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
    """What became of a file: what its job decided, and then where things stand."""
    PROCESSED = "processed"        # placed in the output folder
    DUPLICATE = "duplicate"        # identical to a file already there: nothing placed
    UNPROCESSED = "unprocessed"    # raw, in the unprocessed folder: <unprocessed>/movies-0017
    TRASHED = "trashed"            # deleted from there by the built-in cleanup (or a script)
    CLEARED = "cleared"            # taken out of there since (by you, or the next hopper): noticed
    CONSUMED = "consumed"          # the process script made something new from it, then deleted it
    LOST = "lost"                  # had to be restored, but the original had left the input folder
    RETRIED = "retried"            # sent back to the queue by `hopper retry`; its leftover removed
    REVERTING = "reverting"        # being taken back out of the output folder by `hopper revert`:
    #                                current_path is where it's going (in the unprocessed folder),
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
    """A file as it arrived in the input folder (or as a dry run found it)."""
    id: int
    path: str
    inode: int
    size: int
    mtime_ns: int
    state: str
    first_seen: str
    last_change: str
    generation: Optional[int] = None
    ctime_ns: Optional[int] = None
    fingerprint: Optional[str] = None
    sha256: Optional[str] = None
    removed_at: Optional[str] = None      # when the built-in delete removed it


@dataclass
class Ran(Row):
    """A configuration a hopper has run with."""
    id: int
    format: int
    item: str                             # the hopper, as JSON
    first_used: str
    version: Optional[str] = None         # hopper's
    code: Optional[str] = None            # the checksum of the processor's folder
    about: Optional[str] = None           # JSON: what setup found

    @cached_property
    def said(self) -> Dict[str, Any]:
        """What setup found: consumes, needs_docker, commits; and written, the processor's word
        when it isn't the one in the item (copy, all)."""
        return json.loads(self.about) if self.about else {}

    @cached_property
    def hopper(self) -> contract.Hopper:
        return hopper_of(self.item, self.said.get("written") or "")


def hopper_of(item: str, written: str = "") -> contract.Hopper:
    """A hopper from its JSON; written: the word its processor was asked for by. The JSON says
    move whichever of its names was used, and people like to read back what they wrote."""
    found = resolved.hopper(json.loads(item))
    if written and found.process is not None:
        runs = contract.Command(found.process.source, found.process.arguments, written)
        found = replace(found, process=runs)
    return found


@dataclass
class Job(Row):
    id: int
    name: str                             # movies-0017, movies-dry-0003
    kind: str
    number: int
    state: str
    attempt: int
    created_at: str
    config_id: Optional[int] = None
    process: Optional[str] = None         # what it ran, when that isn't its configuration's processor
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    exit_code: Optional[int] = None
    reason: Optional[str] = None
    progress: Optional[str] = None
    folder: Optional[str] = None          # the job folder, while it exists
    post_index: int = 0
    source: Optional[str] = None          # dry runs: the folder read
    file_limit: Optional[int] = None      # dry runs: at most this many files
    report: Optional[str] = None          # dry runs: path of the report
    item: Optional[str] = None            # its configuration's: the hopper it ran as
    about: Optional[str] = None

    @cached_property
    def hopper(self) -> Optional[contract.Hopper]:
        """The hopper as it was when this job ran: its folders, its processor. None for a job
        from before schema 4 whose configuration isn't known."""
        if self.item is None:
            return None
        return hopper_of(self.item, (json.loads(self.about) if self.about else {}).get("written") or "")

    @cached_property
    def ran(self) -> Optional[contract.Command]:
        """What it ran: the processor and its arguments."""
        if self.process is None:
            return self.hopper.process if self.hopper else None
        try:
            return contract.read_process(self.process)
        except contract.ContractError:        # from before schema 4: only what it was called
            name, *arguments = contract.split_commands(self.process)[0]
            return contract.Command(contract.Source(contract.PATH, name), tuple(arguments))

    @property
    def script(self) -> str:
        """What ran, by name: filebot, move, copy, none."""
        return (self.ran.written or self.ran.name) if self.ran else "the process script"

    @property
    def args(self) -> List[str]:
        """Its processor's own arguments, as they're written (all and none have none)."""
        return self.ran.words[1:] if self.ran else []

    @property
    def script_label(self) -> str:
        return self.ran.shown if self.ran else "the process script"

    @property
    def ok(self) -> bool:
        """The process script finished with exit code 0."""
        return self.exit_code == 0


@dataclass
class Reason(Row):
    """Something said about why a file was set aside."""
    job_file_id: int
    author: str                           # movies-0017, or a person
    at: str
    text: str

    @property
    def shown(self) -> str:
        """As a person reads it: a job's own reasons are about the job, but who reverted a file is
        worth saying."""
        return self.text.replace("reverted", f"reverted by {self.author}", 1) \
            if self.text.startswith("reverted") else self.text


@dataclass
class Pass(Row):
    """A job's file: one it took (with the original as it was then), or one its processor made."""
    id: int
    job_id: int
    path: str                             # where it arrived; for one it made, where it was in output/
    file_id: Optional[int] = None         # None: the processor made it
    # the original, as the job took it
    original_inode: Optional[int] = None
    original_generation: Optional[int] = None
    size: Optional[int] = None
    mtime_ns: Optional[int] = None
    fingerprint: Optional[str] = None
    original_sha256: Optional[str] = None
    removed_at: Optional[str] = None      # when the built-in delete removed it
    # the job's copy, and what was decided
    inode: Optional[int] = None
    generation: Optional[int] = None
    wanted_path: Optional[str] = None     # where it was in output/: where it was to go
    decision: Optional[str] = None
    sha256: Optional[str] = None          # as placed
    # where it is now
    outcome: Optional[str] = None
    current_path: Optional[str] = None    # relative to the folder its outcome names
    fate_note: Optional[str] = None
    reverted_at: Optional[str] = None
    reverted_from: Optional[str] = None
    reasons: List[Reason] = field(default_factory=list)

    @property
    def made(self) -> bool:
        return self.file_id is None

    @property
    def copy(self) -> Tuple[Optional[int], Optional[int]]:
        """The job's copy (or the file it made), as it's followed: inode and generation."""
        return self.inode, self.generation

    @property
    def reason(self) -> Optional[str]:
        """Why it was set aside: the last thing said about it."""
        return self.reasons[-1].shown if self.reasons else None

    @property
    def why(self) -> str:
        """Why it's where it is, in a line: what was said, and what has happened since."""
        return "; ".join(text for text in (self.reason, self.fate_note) if text)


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
    config_id: Optional[int] = None
