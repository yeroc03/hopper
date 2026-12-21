"""Scripts: what a job runs, and how a script is started.

**The processor.** One contract::

    process INPUT OUTPUT [arguments]

INPUT holds copies of the job's files, OUTPUT is empty; what the processor
moves to OUTPUT is placed, what it leaves is set aside. ``process`` is the
executable at the top of the processor's folder, which setup has put in place
(``hopper.setup``): hopper's own move, a clone of a repository, or a folder.
Each job runs from its own copy of that folder (``jobs.snapshot``).

How a processor does its work (all at once, one file at a time through
``each_file``, in a tool container) is its own business: the adapter in
hopper's ``template/`` gives it the means.

**The steps.** ``HOPPER_POSTPROCESS`` lists them, in order, each with its
arguments. ``delete`` and ``cleanup`` hopper does itself (``hopper.builtins``);
every other step is a folder setup has linked into the data folder's
``postprocess/`` under the step's name, and what runs is the executable
``postprocess`` at its top::

    postprocess UNPROCESSED OUTPUT CHANGES [arguments]

Nothing is searched for: each step says where it comes from, and only that
runs.

A script runs through the interpreter on its ``#!`` line, read here rather
than by the kernel, so a script copied over SMB without its execute bit still
runs. A script without one runs with bash.
"""
from __future__ import annotations

import hashlib
import json
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Union

from .spec import contract
from .config import Config
from .spec.contract import ENTRY_POINT, STEP_ENTRY_POINT, Command, ContractError


# In a processor's folder, but not part of it: git's history, and what running it by hand
# leaves (a processor's _simulate.sh keeps its samples there). Never copied or checksummed.
NOT_CODE = (".git", ".hoppertest")


class ScriptError(Exception):
    """What a job would run isn't there, or can't be what's asked."""


@dataclass(frozen=True)
class Script:
    """A processor or a step that's a script: what it is, and the file that runs."""
    command: Command
    path: Path

    @property
    def name(self) -> str:
        """As the history shows it: filebot, move, copy, all, none, notify."""
        return self.command.written or self.command.name

    @property
    def label(self) -> str:
        return self.command.shown

    @property
    def args(self) -> tuple:
        """The arguments it runs with."""
        return self.command.arguments

    @property
    def folder(self) -> Path:
        """The folder it's in (a processor's: each job runs from its own copy of it)."""
        return self.path.parent

    @property
    def args_json(self) -> Optional[str]:
        """Its arguments as the jobs table keeps them: as they're written (all and none
        have none)."""
        written = self.command.words[1:]
        return json.dumps(written) if written else None


@dataclass(frozen=True)
class Builtin:
    """A postprocess step hopper does itself."""
    command: Command

    @property
    def name(self) -> str:
        return self.command.name

    @property
    def args(self) -> tuple:
        return self.command.arguments

    @property
    def label(self) -> str:
        return self.command.shown


@dataclass(frozen=True)
class Missing:
    """A step that's named but isn't in place: noted, and skipped."""
    command: Command
    message: str

    @property
    def name(self) -> str:
        return self.command.name

    @property
    def label(self) -> str:
        return self.command.shown


Step = Union[Script, Builtin, Missing]


# -- the processor -----------------------------------------------------------------------------

def processor(cfg: Config, words: Optional[Sequence[str]] = None) -> Script:
    """What a job runs: the hopper's processor, or what a dry run names (words)."""
    command = cfg.process if not words else named(cfg, words)
    if command.source.kind == contract.STANDARD:
        folder = move_folder(cfg.library_dir)
    else:
        folder = cfg.process_dir
    entry = folder / ENTRY_POINT
    if not entry.is_file():
        raise ScriptError(f"no processor in place: {entry} isn't there (the hopper's history "
                          "says what setup found)")
    return Script(command, entry)


def named(cfg: Config, words: Sequence[str]) -> Command:
    """A processor a dry run names: hopper's own move (by any of its names, all or none),
    or this hopper's processor, by its name or its source, with other arguments."""
    first, *arguments = words
    own = cfg.process
    if own.source.kind != contract.STANDARD and first in (own.name, own.written, str(own.source)):
        return Command(own.source, tuple(arguments), own.written)
    try:
        command = contract.read_process(" ".join(contract.quote(w) for w in words))
    except ContractError as exc:
        raise ScriptError(str(exc)) from None
    if command.source.kind != contract.STANDARD:
        raise ScriptError(f"a dry run tries hopper's move (move, copy, all, none ...) or this "
                          f"hopper's processor ({own.shown}), not {command.source}")
    return command


def move_folder(library_dir: Path) -> Path:
    """hopper's own processor, move: a folder like any processor's."""
    return library_dir / "processors" / contract.MOVE


# -- the steps ---------------------------------------------------------------------------------

def steps(cfg: Config) -> List[Step]:
    """The postprocess steps, in the order they run."""
    return [step(cfg, command) for command in cfg.postprocess]


def step(cfg: Config, command: Command) -> Step:
    if command.source.kind == contract.STANDARD and command.name in contract.BUILT_IN_STEPS:
        return Builtin(command)
    path = cfg.postprocess_dir / command.name / STEP_ENTRY_POINT
    if not path.is_file():
        return Missing(command, f"{command.name} ({command.source}) isn't in place in "
                                f"{cfg.postprocess_dir} (the hopper's history says what "
                                "setup found)")
    return Script(command, path)


def step_folder(library_dir: Path, name: str) -> Path:
    """One of hopper's own steps that's a script: a folder like any postprocessor's."""
    return library_dir / "postprocessors" / name


def step_problem(command: Command, folder: Path) -> Optional[str]:
    """Why a step can't run from this folder (None: it can). Before 0.11 a step was one file:
    in a repository, named like it; by a path, the file itself. Those are refused, saying
    what to rename."""
    if folder.is_file():
        new = folder.with_suffix("") / STEP_ENTRY_POINT
        return (f"{folder} is a file, and a step is a folder with an executable "
                f"{STEP_ENTRY_POINT} in it: move it to {new} and name the folder, {new.parent}")
    if not folder.is_dir():
        return f"{folder} isn't a folder this hopper can see (is it mounted at the same path?)"
    if (folder / STEP_ENTRY_POINT).is_file():
        return None
    problem = f"{command.source} has no {STEP_ENTRY_POINT} at its top"
    if (folder / command.name).is_file():
        return f"{problem}: rename its {command.name} to {STEP_ENTRY_POINT}"
    return f"{problem}: a postprocessor's entry point is the executable {STEP_ENTRY_POINT}"


# -- running -----------------------------------------------------------------------------------

def argv(path: Path, args: Sequence[str] = ()) -> List[str]:
    """The command line that runs a script: its #! interpreter, the script, its arguments."""
    interpreter = ["/bin/bash"]
    try:
        with open(path, "rb") as fh:
            first = fh.readline(512).decode("utf-8", "replace").strip()
    except OSError:
        first = ""
    if first.startswith("#!"):
        parts = shlex.split(first[2:].strip())
        if parts:
            interpreter = parts
    return [*interpreter, str(path), *args]


def checksum(folder: Optional[Path]) -> Optional[str]:
    """A checksum of every file in a folder, names and contents (NOT_CODE aside): tells two
    versions of a processor apart without knowing anything about git."""
    if folder is None:
        return None
    h = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*")
                       if p.is_file() and not set(NOT_CODE) & set(p.relative_to(folder).parts)):
        h.update(str(path.relative_to(folder)).encode() + b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()
