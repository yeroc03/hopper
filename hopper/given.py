"""Given: what a hopper is told, by its file and by its environment.

A hopper can be set up with nothing but variables. Or it can be given a file,
``/config/config.json`` (``HOPPER_CONFIG_DIR``): a stack as JSON
(``docs/stack.md``) with this hopper in it, on its own or among the stack's, in
which case ``HOPPER_NAME`` says which.

The file is turned into the variables it stands for, once, before anything
else looks at them, so the rest of hopper never knows which it was:

- a reference in the file's ``environment`` (``${TOKEN}``) is filled in from the
  container's own variables: secrets come from there, never from the file;
- a variable the container is given wins over the file's, whatever it is, and
  the hopper's history says so. A blank one counts as not given.

``record`` is the other way round: the hopper as JSON, for its database and for
whoever wants to compare it with the file. A running hopper sees its secrets
filled in and can't tell which variables they are, so what isn't its own setting
is kept as the file wrote it, or, over the file, by name. Without a file it isn't
kept at all.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Set, Tuple

from .config import ConfigError
from .spec import contract, resolved, settings
from .spec.contract import ContractError, Hopper

FILE = "config.json"
CONFIG_DIR = "HOPPER_CONFIG_DIR"
REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class Given:
    env: Dict[str, str]                 # the environment, what the file says filled in under it
    said: Optional[Hopper] = None       # the file's hopper, as it's written there
    stack: str = ""                     # and its stack's name
    over: Tuple[str, ...] = ()          # the variables that won over the file's
    notes: Tuple[str, ...] = ()         # what's worth saying about all that


def read(env: Mapping[str, str]) -> Given:
    """What the hopper is told. Raises ConfigError if there's a file and it can't be used."""
    path = Path(env.get(CONFIG_DIR, "").strip() or settings.DEFAULTS["config_dir"]) / FILE
    try:
        text = path.read_text()
    except (FileNotFoundError, NotADirectoryError):
        return Given(dict(env))
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"can't read {path}: {exc}") from None
    try:
        found = resolved.read(text)
        said = _this_one(found, env.get(contract.NAME, "").strip())
    except ContractError as exc:
        raise ConfigError(f"{path}: {exc}") from None

    notes: List[str] = []
    file_says = contract.environment(said)
    for name in _others(said):
        value, missing = _filled(file_says[name], env)
        if missing and not env.get(name, "").strip():
            notes.append(f"{name} needs {', '.join(sorted(missing))}, which the container isn't given: "
                         "it's left unset")
            del file_says[name]
        else:
            file_says[name] = value
    over = tuple(name for name in sorted(file_says) if env.get(name, "").strip() not in ("", file_says[name]))
    for name in over:
        own = name in settings.BY_VARIABLE or name in contract.SHAPE     # anything else may be a secret
        notes.append(f"{name} is {env[name]} in the environment, over the file's {file_says[name]}" if own else
                     f"{name} is set in the environment, over the file's")
    return Given({**env, **file_says, **{name: value for name, value in env.items() if value.strip()}},
                 said, found.name, over, tuple(notes))


def apply(given: Given) -> None:
    """Make what the file says this process's environment, for everything that looks there: who to
    become (PUID), the time zone, the scripts."""
    zone = os.environ.get("TZ")
    os.environ.update(given.env)
    if os.environ.get("TZ") != zone:
        time.tzset()


def _this_one(found: resolved.Resolved, name: str) -> Hopper:
    """Which of a stack's hoppers this is."""
    if not found.hoppers:
        raise ContractError("there's no hopper in it")
    if len(found.hoppers) == 1:
        return found.hoppers[0]
    names = [hopper.name for hopper in found.hoppers]
    if not name:
        raise ContractError(f"it has {', '.join(names)}: HOPPER_NAME says which of them this is")
    if name not in names:
        raise ContractError(f"there's no hopper called {name} in it, only {', '.join(names)}")
    return found.hoppers[names.index(name)]


def _others(said: Hopper) -> List[str]:
    """The variables a file's environment has: everything but hopper's own settings."""
    return [name for name in said.settings if name not in settings.BY_VARIABLE]


def _filled(value: str, env: Mapping[str, str]) -> Tuple[str, Set[str]]:
    """A value with its references filled in, and the ones that couldn't be."""
    missing = {name for name in REFERENCE.findall(value) if not env.get(name, "").strip()}
    return REFERENCE.sub(lambda match: env.get(match.group(1), ""), value), missing


def record(given: Given) -> Hopper:
    """The hopper as it runs, fit to be kept: no secret's value is in it."""
    env = given.env
    hopper = contract.read({name: value for name, value in env.items() if name in contract.SHAPE})
    kept = {name: env[name].strip() for name in settings.BY_VARIABLE
            if name != CONFIG_DIR and env.get(name, "").strip()}
    if given.said is not None:
        for name in _others(given.said):
            kept[name] = f"${{{name}}}" if name in given.over else given.said.settings[name]
    for name in settings.SECRETS:
        if env.get(name, "").strip():
            kept.setdefault(name, f"${{{name}}}")
    return Hopper(hopper.name, hopper.input, hopper.output, hopper.unprocessed, hopper.workspace, hopper.process,
                  hopper.postprocess, kept, dict(given.said.docker) if given.said else {})
