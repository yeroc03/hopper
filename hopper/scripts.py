"""Scripts: finding a hopper's process entry and postprocess steps, and how to run one.

**Process.** The process side is a module, mounted at ``/process``. A module
has a ``dir/`` folder or a ``file/`` folder, never both, and the folder names
its contract:

- ``dir/``: each entry is run once per job as ``entry INPUT OUTPUT [args]``;
- ``file/``: each entry is run once per file as ``entry FILE OUTDIR [args]``,
  by the library's ``each``, which hopper puts in front of it by itself.

Entries are the scripts in that folder. Names starting with ``_`` are
helpers: they never run by themselves. ``HOPPER_PROCESS`` names the entry to
run and its arguments; without it, the folder's only entry runs.

hopper's own library (``library_dir``, in the image) has the same layout:
``dir/`` and ``file/`` entries anyone can name, and ``postprocess/``. A name is
looked up in ``/process`` first, then the library, so an entry of yours
replaces a library one of the same name. A name may leave out its extension:
``filebot`` finds ``filebot.sh``.

**Postprocess.** ``HOPPER_POSTPROCESS`` lists the steps, in order, each with
its arguments: built-ins (``delete``, ``cleanup``), your scripts in
``/postprocess`` and the library's. Without it, every script in
``/postprocess`` runs, in name order, like run-parts.

Dotfiles, editor backups (``*~``) and ``*.disabled``, ``*.md``, ``*.txt`` files
are never scripts. A script runs through the interpreter on its ``#!`` line,
read here rather than by the kernel, so a script copied over SMB without its
execute bit still runs. A script without one runs with bash.
"""
from __future__ import annotations

import hashlib
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union

PROCESS = "process"
POSTPROCESS = "postprocess"
DIR = "dir"                  # the directory contract: entry INPUT OUTPUT [args]
FILE = "file"                # the file contract: entry FILE OUTDIR [args], run by `each`
CONTRACTS = (DIR, FILE)
EACH = "each"                # the library entry that runs a file/ entry once per file

# Built-in postprocess steps: hopper does these itself (see ``hopper.builtins``).
BUILTINS = ("delete", "cleanup")
ALL_STEPS = "*"                   # in HOPPER_POSTPROCESS: every script in /postprocess

NOT_SCRIPTS = (".disabled", ".md", ".txt", ".bak", ".orig")


class ScriptError(Exception):
    """A script that's named can't be found, a name matches two files, or a module
    is laid out wrong."""


@dataclass(frozen=True)
class Script:
    name: str                  # as found: filebot.sh
    path: Path
    args: Tuple[str, ...] = ()
    from_library: bool = False
    contract: str = DIR        # process entries: dir or file

    @property
    def label(self) -> str:
        return " ".join((self.name, *self.args))

    @property
    def folder(self) -> Path:
        """The folder it came from: the module's dir/ or file/, copied into each job."""
        return self.path.parent


@dataclass(frozen=True)
class Builtin:
    """A postprocess step hopper does itself."""
    name: str
    args: Tuple[str, ...] = ()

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


def contract(module: Path) -> Optional[str]:
    """dir or file: which folder a module has. None if it has neither (or isn't there).
    Raises ScriptError if it has both: a module has one granularity."""
    found = [c for c in CONTRACTS if (module / c).is_dir()]
    if len(found) > 1:
        raise ScriptError(f"{module} has both dir/ and file/: a module is one or the other "
                          "(split it into two modules)")
    return found[0] if found else None


def find_process(named: Optional[Sequence[str]], process_dir: Path, library_dir: Path) -> Script:
    """The process entry to run: named (with its arguments), else the module's only entry.
    Raises ScriptError when there's none."""
    mine = contract(process_dir)
    if named:
        name, args = named[0], tuple(named[1:])
        places = ([(process_dir / mine, mine, False)] if mine else []) + \
            [(library_dir / c, c, True) for c in CONTRACTS]
        library_hits: List[Tuple[Path, str]] = []
        for folder, kind, library in places:
            found = _matches(folder, name)
            if len(found) > 1:
                raise ScriptError(f"process entry {name!r} matches more than one file in "
                                  f"{folder}: " + ", ".join(p.name for p in found))
            if found and not library:
                return Script(found[0].name, found[0], args, False, kind)
            if found:
                library_hits.append((found[0], kind))
        if len(library_hits) > 1:
            raise ScriptError(f"hopper's library has {name!r} in both dir/ and file/")
        if library_hits:
            path, kind = library_hits[0]
            return Script(path.name, path, args, True, kind)
        where = f"{process_dir / mine}" if mine else f"{process_dir} (which has no dir/ or file/)"
        raise ScriptError(f"no process entry named {name!r} in {where} or in hopper's library "
                          f"({library_dir}/dir, {library_dir}/file)")
    if mine is None:
        raise ScriptError(f"no process module: {process_dir} has no dir/ or file/ folder, "
                          "and HOPPER_PROCESS names no library entry")
    found = entries(process_dir / mine)
    if len(found) == 1:
        return Script(found[0].name, found[0], (), False, mine)
    if not found:
        raise ScriptError(f"{process_dir / mine} has no entry (helpers starting with _ "
                          "don't count)")
    raise ScriptError(f"{process_dir / mine} has {len(found)} entries ("
                      + ", ".join(p.name for p in found) + "): name one with HOPPER_PROCESS")


def each_script(library_dir: Path) -> Path:
    """The library's `each`, which runs a file/ entry once per file."""
    found = _matches(library_dir / DIR, EACH)
    if not found:
        raise ScriptError(f"hopper's library has no {EACH} in {library_dir / DIR}")
    return found[0]


def find_postprocess(name: str, postprocess_dir: Path, library_dir: Path,
                     args: Sequence[str] = ()) -> Script:
    for folder, library in ((postprocess_dir, False), (library_dir / POSTPROCESS, True)):
        found = _matches(folder, name)
        if len(found) > 1:
            raise ScriptError(f"postprocess script {name!r} matches more than one file in "
                              f"{folder}: " + ", ".join(p.name for p in found))
        if found:
            return Script(found[0].name, found[0], tuple(args), library)
    raise ScriptError(f"no postprocess script named {name!r} in {postprocess_dir} "
                      f"or in hopper's library ({library_dir / POSTPROCESS})")


def postprocess_steps(named: Optional[Sequence[Sequence[str]]], postprocess_dir: Path,
                      library_dir: Path) -> List[Step]:
    """The postprocess steps, in the order they run."""
    if named is None:
        return [Script(p.name, p) for p in entries(postprocess_dir)]
    found: List[Step] = []
    for entry in named:
        if entry[0] == ALL_STEPS:
            found += [Script(p.name, p, tuple(entry[1:])) for p in entries(postprocess_dir)]
            continue
        if entry[0] in BUILTINS:
            found.append(Builtin(entry[0], tuple(entry[1:])))
            continue
        try:
            found.append(find_postprocess(entry[0], postprocess_dir, library_dir, entry[1:]))
        except ScriptError as exc:
            found.append(Missing(entry[0], str(exc)))
    return found


def library(library_dir: Path) -> dict:
    """What ships in the image: {"dir": [...], "file": [...], "postprocess": [...]}."""
    return {kind: [p.name for p in entries(library_dir / kind)]
            for kind in (DIR, FILE, POSTPROCESS)}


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


def checksum(folder: Path) -> str:
    """A checksum of every file in a folder, names and contents: tells two versions of a
    module apart without knowing anything about git."""
    h = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and ".git" not in p.parts):
        h.update(str(path.relative_to(folder)).encode() + b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()
