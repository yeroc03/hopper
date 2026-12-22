"""clash: the postprocess step that places a job's clashes under another name.

A clash is a file the job finished whose name in the output folder a different
file already has. hopper sets it aside, because it can't know which of the two
you want. ``clash [glob ... destination] ...`` in ``HOPPER_POSTPROCESS`` says to
keep both: the new file is placed under another, free name, and the file that
had the name isn't touched. Nothing is ever overwritten.

Its rules are ``move``'s (``spec.rules``), with two differences: the fields
describe the name the file **wanted** in the output folder, not the one it
arrived with, and the destination, when none is given, is ``TEMPLATE``.

The name is found by its number: {num} and {repeat} are empty first, then one
more than the highest number there, so a higher number is always a newer file.
A number is taken when the whole path with it is. A destination with neither
field has one name to offer; when that's taken too, the file stays set aside.

What is placed is what the processor made of the file. When that isn't the file
as it arrived, publishing kept it beside the leftover (``publisher.FINISHED``),
for a hopper with this step; a job from before it had the step has only the
original, which stays set aside. What's placed is recorded as placed: the steps
after this one see it, and ``revert`` takes it back like any other.

Every step here can be cut off and run again. A file is placed as a second link,
then recorded, and only then let go of in the unprocessed folder: placed and not
yet recorded, it's found by its identity rather than placed twice; recorded and
still set aside, it's let go of now.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Optional, Sequence, Tuple

from . import content, fsops, jobs
from .config import Config
from .db import Database
from .model import Job, Outcome, Pass
from .publisher import ARRIVED, FINISHED, place_of, write_why
from .spec import rules
from .spec.settings import NO_HASH

TEMPLATE = "{parent}/{stem}{num}{suffix}"       # Film (1).mkv


def is_clash(p: Pass) -> bool:
    """Set aside because its name was taken, and still there. Not a file revert took back:
    running the steps again mustn't undo that."""
    return (p.decision == p.outcome == Outcome.UNPROCESSED and p.wanted_path is not None
            and p.current_path is not None and p.reverted_at is None)


def _was_placed(p: Pass) -> bool:
    """A clash this step has placed."""
    return p.decision == Outcome.UNPROCESSED and p.outcome == Outcome.PROCESSED and p.reverted_at is None


def place(db: Database, cfg: Config, job: Job, arguments: Sequence[str]) -> str:
    """Place a finished job's clashes under other names. Returns what it did, in words.
    Raises rules.RuleError when the arguments can't be used."""
    wanted = rules.parse(arguments, TEMPLATE)
    cfg = cfg.as_of(job.hopper)
    clashes = [p for p in db.passes.for_job(job.id) if is_clash(p)]
    started = datetime.fromisoformat(job.started_at or job.created_at)
    names = fsops.CaseIndex()
    placed = only_originals = 0
    for p in clashes:
        rule = next((rule for rule in wanted if rule.names(p.wanted_path)), None)
        if rule is None:
            continue
        source = leftover = cfg.unprocessed_dir / p.current_path
        finished = cfg.unprocessed_dir / p.current_path.split("/", 1)[0] / FINISHED / p.wanted_path
        if finished.is_file():
            source = finished
            _follow(db, p, finished)            # before it's placed: how it's found again if this is cut off
        elif p.fate_note == ARRIVED:
            only_originals += 1
            continue
        if not source.is_file():
            continue
        to = _place_one(cfg.output_dir, p, source, rule.destination, started, names)
        if to is None:
            _follow(db, p, leftover)            # it stays, as it arrived
            continue
        with db.transaction():
            db.passes.moved(p.id, Outcome.PROCESSED, str(to), f"placed as {to} by clash")
            known = content.known(cfg.output_dir / to) if cfg.hash != NO_HASH else None
            if known:
                db.passes.hashed(p.id, known)
        placed += 1
    _let_go(db, cfg, job)
    if not clashes:
        return "no clashes"
    message = f"placed {placed} clash{'es' * (placed != 1)} under another name"
    if len(clashes) > placed:
        message += f", left {len(clashes) - placed}"
    if only_originals:
        message += (f"; {only_originals} the processor had changed, and only the original was kept: "
                    f"hopper retry {job.name}")
    db.history.add("placed clashes", job.name, message)
    return message


def _follow(db: Database, p: Pass, path: Path) -> None:
    """The file at path is the one that stands for this input from here on."""
    p.inode, p.generation = jobs.identity(path)
    db.passes.staged(p.id, p.inode, p.generation)


def _let_go(db: Database, cfg: Config, job: Job) -> None:
    """Take what has been placed out of the job's folder in the unprocessed folder: the link
    it was placed by, the original of a file the processor changed, and what was finished and
    not placed. (A folder of that name can be another job's, from before the database was
    reset: only the job's own files are touched.)"""
    passes = db.passes.for_job(job.id)
    for folder in cfg.unprocessed_dir.glob(f"{job.name}*"):
        gone = [folder / place_of(p) for p in passes if _was_placed(p) and _is_the_job_s(p, folder / place_of(p))]
        still_here = any(p.outcome == Outcome.UNPROCESSED and p.current_path
                         and p.current_path.startswith(f"{folder.name}/") for p in passes)
        if gone or still_here:
            fsops.remove_tree(folder / FINISHED)
            for path in gone:
                path.unlink()
            write_why(folder, job, db)
            fsops.remove_empty_dirs(folder, keep_root=False)


def _is_the_job_s(p: Pass, path: Path) -> bool:
    """Whether this is the file the job placed, or its original just as it arrived."""
    if jobs.same_identity(jobs.identity(path), p.copy):
        return True
    try:
        st = path.lstat()
    except OSError:
        return False
    return not p.made and (st.st_size, st.st_mtime_ns) == (p.size, p.mtime_ns)


def _place_one(root: Path, p: Pass, source: Path, template: str, started: datetime,
               names: fsops.CaseIndex) -> Optional[PurePosixPath]:
    """Link source into root under a free name of the template's. Returns that name, or
    None when there's none."""
    mtime = source.lstat().st_mtime

    def named(number: int) -> Optional[PurePosixPath]:
        return rules.destination(template, p.wanted_path, mtime, started, number)

    has_number = rules.number_field(template) is not None
    ours, number = _numbers_there(root, p, template, mtime, started)
    if ours is not None:
        return named(ours)                      # placed just before it was cut off
    if number > 0 and not has_number:
        return None
    before = None
    while True:
        to = named(number)
        if to is None or ".." in to.parts:
            return None
        why = jobs.obstacle(root, str(to), names)
        if why is None:
            try:
                fsops.link(source, root / to)
                names.add(root / to, root)
                return to
            except FileExistsError:             # another hopper, just now
                why = f"{to} is taken"
        if not has_number or why == before:     # the same for the next number: a folder above is in the way
            return None
        number, before = number + 1, why


def _numbers_there(root: Path, p: Pass, template: str, mtime: float,
                   started: datetime) -> Tuple[Optional[int], int]:
    """The number this very file already has in root, if it's there; and the first number to
    try: one more than the highest that's taken, 0 when none is."""
    numbers = {0}
    if rules.number_field(template) is not None:
        numbered = rules.Numbered(template, p.wanted_path, mtime, started)
        if (root / numbered.folder).is_dir():
            found = (numbered.number_of(name) for name in os.listdir(root / numbered.folder))
            numbers |= {number for number in found if number is not None}
    first = 0
    for number in sorted(numbers):
        to = rules.destination(template, p.wanted_path, mtime, started, number)
        if to is None or not os.path.lexists(root / to):
            continue
        if jobs.same_identity(jobs.identity(root / to), p.copy):
            return number, number
        first = number + 1
    return None, first
