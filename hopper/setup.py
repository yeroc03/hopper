"""Setup: puts a hopper's code in place, before anything of it runs.

A hopper always runs its processor from ``data/process`` and its steps from
``data/postprocess`` (in the container, ``/process`` and ``/postprocess`` link
there). What's in them is what HOPPER_PROCESS and HOPPER_POSTPROCESS say,
each by its source (``hopper.contract``), and setup makes it so::

    data/process             -> the processor's folder: hopper's move in its library,
                                hopper's clone of a repository, or a folder
    data/postprocess/NAME    -> the folder of each step that's a script: the library's,
                                hopper's clone of a repository, or a folder
    data/sources/NAME-ID     hopper's clones of repositories (``hopper.repo``)

Both are made afresh from nothing every time, so nothing that was there
before is ever run, and clones no source names any more are removed. Then
what's in place is checked: the processor has an executable ``process``, and
every step an executable ``postprocess``.

Setup runs when the manager starts, and again every scan until it succeeds;
until then no job starts. A processor's ``hopper.toml``, if it has one, says
what it is (``spec.manifest``): setup reads it, for the manager to keep
with the hopper's config, where the web UI finds it.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping

from . import fsops, repo, scripts
from .spec import contract, manifest
from .config import Config
from .spec.contract import ENTRY_POINT, Command, Source


class SetupError(Exception):
    """The code can't be put in place. The message says why."""


@dataclass
class Done:
    """What setup put in place."""
    says: dict                                             # the processor's hopper.toml (spec.manifest)
    commits: Dict[str, str] = field(default_factory=dict)  # source -> its commit
    notes: List[str] = field(default_factory=list)         # one line per thing to say


def setup(cfg: Config, env: Mapping[str, str]) -> Done:
    """Put the hopper's processor and steps in place. Raises SetupError, having changed
    nothing in data/process or data/postprocess, if they can't be."""
    done = Done(manifest.empty())
    clones = _clone(cfg, env, done)
    process = _processor_folder(cfg, cfg.process.source, clones)
    steps = {step.name: _step_folder(cfg, step, clones) for step in cfg.postprocess
             if not _built_in(step)}
    _link(cfg.process_dir, process)
    _fill(cfg.postprocess_dir, steps)
    _prune(cfg)
    done.says = _about(process, done)
    return done


def clone_folder(cfg: Config, source: Source) -> Path:
    """Where hopper keeps its clone of a repository: named for it, and for exactly that
    address and ref, so a changed setting is a clone of its own."""
    digest = hashlib.sha256(str(source).encode()).hexdigest()[:10]
    return cfg.sources_dir / f"{source.name}-{digest}"


def _clone(cfg: Config, env: Mapping[str, str], done: Done) -> Dict[Source, Path]:
    """Every repository the hopper's code comes from, cloned or brought up to its pin."""
    sources = cfg.git_sources()
    if not sources:
        return {}
    try:
        git_env = repo.git_env(repo.token(cfg, env))
    except repo.RepoError as exc:
        raise SetupError(str(exc)) from None
    clones: Dict[Source, Path] = {}
    for source in sources:
        try:
            found = repo.sync(clone_folder(cfg, source), source.where, source.ref, git_env)
        except repo.RepoError as exc:
            raise SetupError(f"{source}: {exc}") from None
        clones[source] = found.folder
        done.commits[str(source)] = found.commit
        done.notes.append(f"{source.name}: {found.summary}")
    return clones


def _prune(cfg: Config) -> None:
    """Remove the clones no source names any more."""
    wanted = {clone_folder(cfg, s) for s in cfg.git_sources()}
    if cfg.sources_dir.is_dir():
        for old in cfg.sources_dir.iterdir():
            if old not in wanted:
                fsops.remove_tree(old)


def _processor_folder(cfg: Config, source: Source, clones: Dict[Source, Path]) -> Path:
    if source.kind == contract.STANDARD:
        folder = scripts.move_folder(cfg.library_dir)
    elif source.kind == contract.GIT:
        folder = clones[source]
    else:
        folder = Path(source.where)
        if not folder.is_dir():
            raise SetupError(f"the processor {source} isn't a folder this hopper can see "
                             "(is it mounted at the same path?)")
    if not (folder / ENTRY_POINT).is_file():
        raise SetupError(f"the processor {source} has no {ENTRY_POINT} at its top: a "
                         f"processor's entry point is the executable {ENTRY_POINT}")
    return folder


def _built_in(step: Command) -> bool:
    return step.source.kind == contract.STANDARD and step.name in contract.BUILT_IN_STEPS


def _step_folder(cfg: Config, step: Command, clones: Dict[Source, Path]) -> Path:
    source = step.source
    if source.kind == contract.STANDARD:
        folder = scripts.step_folder(cfg.library_dir, step.name)
    elif source.kind == contract.GIT:
        folder = clones[source]
    else:
        folder = Path(source.where)
    problem = scripts.step_problem(step, folder)
    if problem:
        raise SetupError(f"the step {step.name}: {problem}")
    return folder


def _link(link: Path, target: Path) -> None:
    """link -> target, replacing whatever link was, in one rename."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_dir() and not link.is_symlink():
        fsops.remove_tree(link)
    tmp = link.with_name(link.name + ".new")
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)


def _fill(folder: Path, steps: Dict[str, Path]) -> None:
    """folder holding exactly one link per step, made afresh and swapped into place."""
    tmp = folder.with_name(folder.name + ".new")
    fsops.remove_tree(tmp)
    tmp.mkdir(parents=True)
    for name, path in steps.items():
        os.symlink(path, tmp / name)
    old = folder.with_name(folder.name + ".old")
    fsops.remove_tree(old)
    if os.path.lexists(folder):
        os.rename(folder, old)
    os.rename(tmp, folder)
    fsops.remove_tree(old)


def _about(folder: Path, done: Done) -> dict:
    """What the processor's hopper.toml says, if it has one (``spec.manifest``)."""
    path = folder / manifest.FILE
    if not path.is_file():
        return manifest.empty()
    try:
        says, problems = manifest.read(path.read_text())
    except (OSError, UnicodeDecodeError) as exc:
        says, problems = manifest.empty(), [str(exc)]
    if problems:
        done.notes.append(f"the processor's {manifest.FILE} isn't all right ({'; '.join(problems)}): "
                          "it's run all the same")
    return says
