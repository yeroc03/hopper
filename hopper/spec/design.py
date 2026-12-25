"""design: a stack as it's designed, the form a .stack file holds.

    {"format": 1, "stack": "books", "variables": {"BOOKS": "/volume2/books"},
     "hoppers": [{"name": "pdfs", "input": "${BOOKS}/_download"}, ...]}

It's the JSON ``resolved`` reads and writes, field for field, but it says only what
somebody chose, in the words they chose. So it can say four things a .json can't:

    variables             ${BOOKS} stays ${BOOKS}. Each name's default is on the stack,
                          or null when the env file has to give it a value
    what's left to hopper a setting nobody chose isn't there
    a hopper not finished one that has no input yet
    unattached_folders    folders no hopper uses yet

Here a hopper is its item, the very dict that's in the JSON. ``resolve`` is the way to a
.json: a design and an env file's values in, a ``Resolved`` out, whose hoppers can run.

Only a name listed in ``variables`` is a variable. Any other $ is text, so a shell
command among a processor's arguments is left alone.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import contract, resolved, settings
from .contract import ContractError
from .resolved import Resolved

KEYS = ("format", "stack", "variables", "hoppers", "unattached_folders")
FOLDERS = ("input", "output", "unprocessed", "workspace")
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
ORDER = ("kind", *resolved.HOPPER_KEYS, "location", "arguments", *(setting.key for setting in settings.SETTINGS),
         *resolved.DOCKER_KEYS)                             # a hopper's fields, as they're written
LOOKS_LIKE_ONE = re.compile(r"\$\{[^}]*\}|^\$\w*")          # in a folder, a $ is hardly ever anything else


@dataclass(frozen=True)
class Design:
    name: str
    hoppers: Tuple[Dict[str, Any], ...] = ()                # each one's item, as in the JSON
    variables: Dict[str, Optional[str]] = field(default_factory=dict)   # name -> default (None: the env file's)
    unattached_folders: Tuple[str, ...] = ()


# -- reading and writing -----------------------------------------------------------------------

def read(text: str) -> Design:
    """A stack from a .stack's text, or a .json's. Raises ContractError, saying where, for
    anything that couldn't be one, whatever its variables turn out to be."""
    said = resolved.outside(text, KEYS)
    variables = _variables(said.get("variables", {}))
    hoppers = resolved.each_hopper(said, lambda one: _checked(one, variables))
    return Design(said["stack"], tuple(hoppers), variables, _unattached(said.get("unattached_folders", []), variables))


def write(design: Design) -> str:
    """A .stack's text, the same every time for the same stack. Raises ContractError if it isn't one."""
    said: Dict[str, Any] = {"format": resolved.FORMAT, "stack": design.name}
    if design.variables:
        said["variables"] = dict(sorted(design.variables.items()))
    said["hoppers"] = list(design.hoppers)
    if design.unattached_folders:
        said["unattached_folders"] = sorted(design.unattached_folders)
    read(json.dumps(said))
    said["hoppers"] = [_in_order(one) for one in sorted(design.hoppers, key=lambda one: one["name"])]
    return resolved.as_text(said) + "\n"


def _in_order(said: Any) -> Any:
    """A hopper's item with its fields in the order docs/stack.md has them, and any others by name."""
    if isinstance(said, list):
        return [_in_order(one) for one in said]
    if not isinstance(said, dict):
        return said
    ours = sorted((key for key in said if key in ORDER), key=ORDER.index)
    return {key: _in_order(said[key]) for key in (*ours, *sorted(set(said) - set(ours)))}


# -- resolving ---------------------------------------------------------------------------------

def resolve(design: Design, values: Mapping[str, str]) -> Resolved:
    """The stack with nothing left to fill in: values, an env file's, in place of its variables,
    and a variable's default where the env file has no value (or an empty one).

    A value from the env file may be a secret, and only whoever wrote it knows. So where one could be
    kept, in a hopper's environment and in what's docker's own, it stays a name, ${TOKEN}. A
    secret of hopper's that turns out blank isn't one, and is left out.

    Raises ContractError when a name has no value, a hopper isn't finished, or a value won't do."""
    known = known_values(design, values)
    shown = {name: None if values.get(name) else default for name, default in design.variables.items()}
    items = [_filled(one, known, shown) for one in design.hoppers]
    missing = sorted({name for one in items for name in _unfilled(one) if name in known and known[name] is None})
    if missing:
        raise ContractError(f"{' and '.join(missing)} {'have' if missing[1:] else 'has'} no value: "
                            f"the env file has to give {'them' if missing[1:] else 'it'}")
    found = resolved.each_hopper({"stack": design.name, "hoppers": items}, resolved.hopper)
    for hopper in found:
        resolved.item(hopper)                               # raises for a folder that isn't one, now it's filled in
    return Resolved(design.name, tuple(found))


Values = Mapping[str, Optional[str]]                        # by variable; None: it stays a name


def known_values(design: Design, values: Mapping[str, str]) -> Dict[str, Optional[str]]:
    """Each variable's value: the env file's (an empty one is none), or its default."""
    return {name: values.get(name) or default for name, default in design.variables.items()}


def _filled(one: Mapping[str, Any], known: Values, shown: Values) -> Dict[str, Any]:
    """A hopper's item with its variables filled in, by shown where a secret could be."""
    found = fill(one, known)
    if "environment" in one:
        plain = (*settings.NO_SECRET, *settings.BY_VARIABLE)
        values = {name: fill(text, known if name in plain else shown) for name, text in one["environment"].items()}
        found["environment"] = {name: value for name, value in values.items() if value or name not in settings.SECRETS}
    if "docker" in one:
        found["docker"] = {key: fill(value, known if key in resolved.DOCKER_KEYS else shown)
                           for key, value in one["docker"].items()}
    _numbers(found.get("preprocess", {}), settings.PREPROCESS)
    _numbers(found.get("process", {}), settings.PROCESS)
    for step in found.get("postprocess", []):
        _numbers(step, settings.POSTPROCESS)
    return found


def fill(value: Any, values: Values) -> Any:
    """A JSON value with its variables filled in, in every text inside it. One with no value stays a name."""
    if isinstance(value, dict):
        return {key: fill(one, values) for key, one in value.items()}
    if isinstance(value, list):
        return [fill(one, values) for one in value]
    if not isinstance(value, str):
        return value
    return VARIABLE.sub(lambda found: found[0] if values.get(found[1]) is None else values[found[1]], value)


def _numbers(part: Dict[str, Any], place: str) -> None:
    """A variable's value is text: where a setting is a number, it's made one, if it can be."""
    for setting in settings.of(place):
        value = part.get(setting.key)
        if isinstance(setting.default, int) and isinstance(value, str) and value.isdecimal():
            part[setting.key] = int(value)


def _unfilled(item: Mapping[str, Any]) -> List[str]:
    """The names still in an item, where a name can't stay."""
    docker = [item.get("docker", {}).get(key) for key in resolved.DOCKER_KEYS]
    return _names_in([docker, *(value for key, value in item.items() if key not in ("environment", "docker"))])


def _names_in(value: Any) -> List[str]:
    """Every ${NAME} in a JSON value."""
    return VARIABLE.findall(json.dumps(value))


# -- checks --------------------------------------------------------------------------------------

def _variables(said: Any) -> Dict[str, Optional[str]]:
    if not isinstance(said, dict):
        raise ContractError("variables is an object: {\"BOOKS\": \"/volume2/books\", \"PROCESSORS\": null}")
    for name, default in said.items():
        if not VARIABLE.fullmatch(f"${{{name}}}"):
            raise ContractError(f"variables: {name!r} can't be a variable's name (letters, digits and _, not starting with a digit)")
        if default is not None and not isinstance(default, str):
            raise ContractError(f"variables: {name} is text, in quotes, or null, not {json.dumps(default)}")
        for other in VARIABLE.findall(default or ""):
            if other in said:
                raise ContractError(f"variables: {name} is written with ${{{other}}}, and a default is only text: write its value")
    return dict(said)


def _unattached(said: Any, variables: Mapping[str, Any]) -> Tuple[str, ...]:
    if not isinstance(said, list) or not all(isinstance(one, str) for one in said):
        raise ContractError("unattached_folders is a list of text, a folder each")
    for folder in said:
        if not _rooted(folder, "/", variables, "unattached_folders").startswith("/"):
            raise ContractError(f"unattached_folders: {folder} isn't an absolute path")
        if said.count(folder) > 1:
            raise ContractError(f"unattached_folders: {folder} is there twice")
    return tuple(said)


def _checked(one: Any, variables: Mapping[str, Any]) -> Any:
    """A hopper's item as it is, if it could be a hopper. What its variables will be isn't known, so
    something that would do stands in for each, and resolved's reader finds whatever else is wrong."""
    resolved.hopper(_stood_in(one, variables) if isinstance(one, dict) else one)
    return one


def _stood_in(one: Mapping[str, Any], variables: Mapping[str, Any]) -> Dict[str, Any]:
    found = {"input": "/", **one}                           # it may have none yet
    for key in FOLDERS:
        if isinstance(found.get(key), str):
            found[key] = _rooted(found[key], "/", variables, key)
    if isinstance(found.get("preprocess"), dict):
        found["preprocess"] = _unsettled(found["preprocess"], settings.PREPROCESS, variables)
    if isinstance(found.get("process"), dict):
        found["process"] = _command(found["process"], settings.PROCESS, variables)
    if isinstance(found.get("postprocess"), list):
        found["postprocess"] = [_command(step, settings.POSTPROCESS, variables) if isinstance(step, dict) else step
                                for step in found["postprocess"]]
    return found


def _command(said: Mapping[str, Any], place: str, variables: Mapping[str, Any]) -> Dict[str, Any]:
    found = _unsettled(said, place, variables)
    if isinstance(found.get("location"), str):
        start = "https://" if found.get("kind") == contract.GIT else "/"
        found["location"] = _rooted(found["location"], start, variables, place)
    return found


def _rooted(text: str, start: str, variables: Mapping[str, Any], where: str) -> str:
    """A folder or an address, with a start for it when that's a variable's to say. Raises for a
    variable that isn't one of the stack's."""
    for found in LOOKS_LIKE_ONE.findall(text):
        if found[2:-1] not in variables or not VARIABLE.fullmatch(found):
            raise ContractError(f"{where}: {found} isn't one of its variables ({', '.join(variables) or 'it has none'})")
    return start + text if text.startswith("$") else text


def _unsettled(said: Mapping[str, Any], place: str, variables: Mapping[str, Any]) -> Dict[str, Any]:
    """A part without the settings a variable will give."""
    keys = [setting.key for setting in settings.of(place)]
    return {key: value for key, value in said.items()
            if key not in keys or not any(name in variables for name in _names_in(value))}
