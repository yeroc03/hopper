"""Scripts: finding a pipeline's process and postprocess scripts, and how to run one.

Two places hold scripts, each with process/ and postprocess/ inside:

- your scripts folder (``scripts_dir``, mounted from the NAS): the scripts
  that serve your purposes. What's here runs by itself.
- hopper's library (``library_dir``, inside the image): general-purpose
  scripts that ship with hopper (copy, flatten, cleanup, gotify ...). These
  run only when a pipeline names them.

A name is looked up in your folder first, then the library, so a script of
yours replaces a library script of the same name. A name may leave out the
extension: ``movies`` finds ``movies.sh``.

A script may be named with arguments of its own (``suffix _%Y%m%d``): they
follow the arguments hopper gives it.

When a pipeline doesn't name its scripts:

- process: ``process/<pipeline name>`` in your folder; else the only script
  there, if the container has just one pipeline; else none, and the pipeline
  waits for one.
- postprocess: every script directly in your ``postprocess/`` folder, in name
  order, like run-parts: ``10-cleanup`` before ``90-gotify``.

Names starting with ``_`` never run by themselves, only when named. Dotfiles,
editor backups (``*~``) and ``*.disabled``, ``*.md``, ``*.txt`` files are
never scripts.

A script runs through the interpreter on its ``#!`` line, read here rather
than by the kernel, so a script copied over SMB without its execute bit
still runs. A script without one runs with bash.
"""
from __future__ import annotations

import hashlib
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union

PROCESS = "process"
POSTPROCESS = "postprocess"

NOT_SCRIPTS = (".disabled", ".md", ".txt", ".bak", ".orig")


class ScriptError(Exception):
    """A script that's named can't be found, or a name matches two files."""


@dataclass(frozen=True)
class Script:
    name: str                  # as found: movies.sh
    path: Path
    args: Tuple[str, ...] = ()
    from_library: bool = False

    @property
    def label(self) -> str:
        return " ".join((self.name, *self.args))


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


def find(kind: str, name: str, scripts_dir: Path, library_dir: Path,
         args: Sequence[str] = ()) -> Script:
    """The script a name refers to: yours first, then the library's."""
    for folder, library in ((scripts_dir / kind, False), (library_dir / kind, True)):
        found = _matches(folder, name)
        if len(found) > 1:
            raise ScriptError(f"{kind} script {name!r} matches more than one file in {folder}: "
                              + ", ".join(p.name for p in found))
        if found:
            return Script(found[0].name, found[0], tuple(args), library)
    raise ScriptError(f"no {kind} script named {name!r} in {scripts_dir / kind} "
                      f"or in hopper's library ({library_dir / kind})")


def own_scripts(kind: str, scripts_dir: Path) -> List[Path]:
    """The scripts in your folder for this kind, in name order."""
    folder = scripts_dir / kind
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if is_script_file(p)), key=lambda p: p.name)


def process_script(pipeline_name: str, named: Optional[Sequence[str]], scripts_dir: Path,
                   library_dir: Path, only_pipeline: bool) -> Script:
    """The process script for a pipeline: named (with its arguments) or found by the
    pipeline's name. Raises ScriptError when there's none."""
    if named:
        return find(PROCESS, named[0], scripts_dir, library_dir, named[1:])
    own = [p for p in own_scripts(PROCESS, scripts_dir) if not p.name.startswith("_")]
    by_name = [p for p in own if p.name == pipeline_name or p.name.split(".", 1)[0] == pipeline_name]
    if len(by_name) > 1:
        raise ScriptError(f"process script {pipeline_name!r} matches more than one file: "
                          + ", ".join(p.name for p in by_name))
    if by_name:
        return Script(by_name[0].name, by_name[0])
    if only_pipeline and len(own) == 1:
        return Script(own[0].name, own[0])
    raise ScriptError(f"no process script for {pipeline_name}: put "
                      f"{scripts_dir / PROCESS / (pipeline_name + '.sh')} in place, "
                      "or name one with process_script")


@dataclass(frozen=True)
class Missing:
    """A postprocess script that's named but can't be found: noted, and skipped."""
    name: str
    message: str

    @property
    def label(self) -> str:
        return self.name


def postprocess_scripts(named: Optional[Sequence[Sequence[str]]], scripts_dir: Path,
                        library_dir: Path) -> List[Union[Script, Missing]]:
    """The postprocess scripts for a pipeline, in the order they run."""
    if named is None:
        return [Script(p.name, p) for p in own_scripts(POSTPROCESS, scripts_dir)
                if not p.name.startswith("_")]
    found: List[Union[Script, Missing]] = []
    for entry in named:
        try:
            found.append(find(POSTPROCESS, entry[0], scripts_dir, library_dir, entry[1:]))
        except ScriptError as exc:
            found.append(Missing(entry[0], str(exc)))
    return found


def library(library_dir: Path) -> dict:
    """What ships in the image, by kind: {"process": [...], "postprocess": [...]}."""
    return {kind: [p.name for p in sorted((library_dir / kind).iterdir()) if is_script_file(p)]
            if (library_dir / kind).is_dir() else [] for kind in (PROCESS, POSTPROCESS)}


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


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
