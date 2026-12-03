"""Scripts: finding a hopper's process script and postprocess steps, and how to run one.

**Process.** There is one contract::

    process.sh INPUT OUTPUT [arguments]

INPUT holds copies of the job's files, OUTPUT is empty; what the script
moves to OUTPUT is placed, what it leaves is set aside. The first word of
``HOPPER_PROCESS`` names what runs, the rest are its arguments:

- ``.`` (or ``process``, or ``process.sh``, ``process.py`` ...): the module
  mounted at ``/process``: the one file called ``process``, with any
  extension, at its top. Unset, ``HOPPER_PROCESS`` means ``.``.
- a name from hopper's library (``library_dir``/process: ``move``, also
  called ``copy`` and ``rename``), with or without its extension;
- ``none`` (or ``null``): nothing runs; every file of the job is set aside.

How a module does its work (all at once, one file at a time through
``each_file``, in a tool container) is its own business: the adapter in
hopper's ``template/`` gives it the means.

**Postprocess.** ``HOPPER_POSTPROCESS`` lists the steps, in order, each with
its arguments: built-ins (``delete``, ``cleanup``), your scripts in
``/postprocess``, the module's own (its ``postprocess/`` folder) and the
library's, looked for in that order, so yours win. Without it, every script
in ``/postprocess`` runs, in name order, like run-parts; a module's steps
run only when they're named.

Dotfiles, editor backups (``*~``) and ``*.disabled``, ``*.md``, ``*.txt`` files
are never scripts, nor are names starting with ``_`` (helpers). A script runs
through the interpreter on its ``#!`` line, read here rather than by the
kernel, so a script copied over SMB without its execute bit still runs. A
script without one runs with bash.
"""
from __future__ import annotations

import hashlib
import json
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union

PROCESS = "process"               # the module's process script: process.sh, process.py ...
POSTPROCESS = "postprocess"
MODULE = "."                      # in HOPPER_PROCESS: the module mounted at /process

# Built-in postprocess steps: hopper does these itself (see ``hopper.builtins``).
BUILTINS = ("delete", "cleanup")
NONE = "none"                     # HOPPER_PROCESS none (or null): nothing runs
ALL_STEPS = "*"                   # in HOPPER_POSTPROCESS: every script in /postprocess

NOT_SCRIPTS = (".disabled", ".md", ".txt", ".bak", ".orig")
# Library steps that have gone, and what to write instead (CHANGELOG.md).
RETIRED = {"gotify": "the gotify step is now notify, which sends where APPRISE_URLS says: "
                     "APPRISE_URLS=gotify://HOST/TOKEN (docs/notifications.md)"}


class ScriptError(Exception):
    """A script that's named can't be found, a name matches two files, or a module
    is laid out wrong."""


@dataclass(frozen=True)
class Script:
    name: str                  # as found: process.sh, move.py, copy
    path: Optional[Path]       # None for process none
    args: tuple = ()
    from_library: bool = False

    @property
    def label(self) -> str:
        return " ".join((self.name, *self.args))

    @property
    def folder(self) -> Optional[Path]:
        """The folder it came from (the module, or the library's process/): each job
        runs from its own copy of it."""
        return self.path.parent if self.path else None

    @property
    def is_none(self) -> bool:
        return self.path is None

    @property
    def args_json(self) -> Optional[str]:
        """Its arguments as the jobs table keeps them (None for none)."""
        return json.dumps(list(self.args)) if self.args else None


NOTHING = Script(NONE, None, from_library=True)


@dataclass(frozen=True)
class Builtin:
    """A postprocess step hopper does itself."""
    name: str
    args: tuple = ()

    @property
    def label(self) -> str:
        return " ".join((self.name, *self.args))


@dataclass(frozen=True)
class Missing:
    """A postprocess script that's named but can't be found: noted, and skipped."""
    name: str
    message: str

    @property
    def label(self) -> str:
        return self.name


Step = Union[Script, Builtin, Missing]


def is_script_file(path: Path) -> bool:
    name = path.name
    return (path.is_file() and not name.startswith(".") and not name.endswith("~")
            and not name.endswith(NOT_SCRIPTS))


def _matches(folder: Path, name: str) -> List[Path]:
    if not folder.is_dir():
        return []
    exact = folder / name
    if is_script_file(exact):
        return [exact]
    return sorted(p for p in folder.iterdir()
                  if is_script_file(p) and p.name.split(".", 1)[0] == name and "." in p.name)


def entries(folder: Path) -> List[Path]:
    """The scripts in a folder that run by themselves (not helpers), in name order."""
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if is_script_file(p) and not p.name.startswith("_")),
                  key=lambda p: p.name)


def is_module_name(word: str) -> bool:
    """Whether a HOPPER_PROCESS first word means the mounted module: ".", "process",
    "process.sh", "process.py" ..."""
    return word == MODULE or word.split(".", 1)[0] == PROCESS


def module_script(process_dir: Path) -> Path:
    """The module's process script: the file at its top called process, with any extension."""
    found = _matches(process_dir, PROCESS)
    if len(found) > 1:
        raise ScriptError(f"{process_dir} has {len(found)} process scripts ("
                          + ", ".join(p.name for p in found) + "): a module has one")
    if found:
        return found[0]
    hint = " (nothing is mounted there)" if not process_dir.is_dir() else ""
    raise ScriptError(f"no process script in {process_dir}{hint}")


def find_process(named: Optional[Sequence[str]], process_dir: Path, library_dir: Path) -> Script:
    """What runs: the module's process script, a library script, or nothing (none).
    named is HOPPER_PROCESS as words; None means unset, which is the module."""
    if named is not None and (not named or (named[0] in ("none", "null") and len(named) == 1)):
        return NOTHING
    words = list(named) if named else [MODULE]
    name, args = words[0], tuple(words[1:])
    if is_module_name(name):
        entry = module_script(process_dir)
        if name not in (MODULE, PROCESS) and name != entry.name:
            raise ScriptError(f"HOPPER_PROCESS names {name}, but the module's process script "
                              f"is {entry.name}")
        return Script(entry.name, entry, args, False)
    found = _matches(library_dir / PROCESS, name)
    if len(found) > 1:
        raise ScriptError(f"{name!r} matches more than one file in hopper's library: "
                          + ", ".join(p.name for p in found))
    if found:
        return Script(found[0].name, found[0], args, True)
    raise ScriptError(f"{name!r} isn't in hopper's library ({library_dir / PROCESS}); for "
                      f"the module at {process_dir}, write . as the first word")


def step_folders(postprocess_dir: Path, library_dir: Path,
                 module_dir: Optional[Path] = None) -> List[Tuple[Path, bool]]:
    """Where a named step is looked for, in order, each with "is it the library's": yours
    (/postprocess), the module's own postprocess/ folder, then hopper's library."""
    folders = [(postprocess_dir, False)]
    if module_dir is not None:
        folders.append((module_dir / POSTPROCESS, False))
    folders.append((library_dir / POSTPROCESS, True))
    return folders


def find_postprocess(name: str, postprocess_dir: Path, library_dir: Path,
                     args: Sequence[str] = (), module_dir: Optional[Path] = None) -> Script:
    folders = step_folders(postprocess_dir, library_dir, module_dir)
    for folder, library in folders:
        found = _matches(folder, name)
        if len(found) > 1:
            raise ScriptError(f"postprocess script {name!r} matches more than one file in "
                              f"{folder}: " + ", ".join(p.name for p in found))
        if found:
            return Script(found[0].name, found[0], tuple(args), library)
    places = [str(postprocess_dir)]
    if module_dir is not None:
        places.append(f"the module's {POSTPROCESS}/")
    places.append(f"hopper's library ({library_dir / POSTPROCESS})")
    hint = f": {RETIRED[name]}" if name in RETIRED else ""
    raise ScriptError(f"no postprocess script named {name!r} in "
                      + ", ".join(places[:-1]) + f" or {places[-1]}{hint}")


def postprocess_steps(named: Optional[Sequence[Sequence[str]]], postprocess_dir: Path,
                      library_dir: Path, module_dir: Optional[Path] = None) -> List[Step]:
    """The postprocess steps, in the order they run. module_dir: the module whose own
    postprocess/ folder named steps are also looked for in (the job's copy of it)."""
    if named is None:
        return [Script(p.name, p) for p in entries(postprocess_dir)]
    found: List[Step] = []
    for entry in named:
        if entry[0] == ALL_STEPS:
            found += [Script(p.name, p) for p in entries(postprocess_dir)]
            continue
        if entry[0] in BUILTINS:
            found.append(Builtin(entry[0], tuple(entry[1:])))
            continue
        try:
            found.append(find_postprocess(entry[0], postprocess_dir, library_dir, entry[1:],
                                          module_dir))
        except ScriptError as exc:
            found.append(Missing(entry[0], str(exc)))
    return found


def library(library_dir: Path) -> dict:
    """What ships in the image: {"process": [...], "postprocess": [...]}."""
    return {kind: [p.name for p in entries(library_dir / kind)]
            for kind in (PROCESS, POSTPROCESS)}


# -- running ---------------------------------------------------------------------------------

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
    """A checksum of every file in a folder, names and contents: tells two versions of a
    module apart without knowing anything about git."""
    if folder is None:
        return None
    h = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and ".git" not in p.parts):
        h.update(str(path.relative_to(folder)).encode() + b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()
