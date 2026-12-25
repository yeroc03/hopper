"""resolved: a stack with nothing left to fill in, the form a .json file holds.

    {"format": 1, "stack": "media", "hoppers": [{"name": "movies", ...}, ...]}

It's its format, its name and its hoppers, and each hopper is all there: its
folders as absolute paths, every default written in, times in seconds. So one
can be lifted out and stand alone, and a single hopper's file, the one it runs
from, is the same thing with one hopper in it. ``docs/stack.md`` describes each
field.

``write`` says the same stack in the same words every time, however it was
written before: hoppers by name, fields in a fixed order. ``read`` undoes it.
Read by hand-made JSON's standards, too: only a hopper's name and input are
needed, the rest is hopper's defaults; anything misspelt or misplaced is an
error that says where.

What isn't here: how the stack was designed, which a .stack says (``design``):
its variables, what was left to hopper, what isn't finished. The values of
secrets aren't either, only references to them (${TOKEN}).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import astuple, dataclass
from pathlib import PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import contract, folders, settings
from .contract import Command, ContractError, Hopper

FORMAT = 1
NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")                   # as compose's project names
REFERENCE = re.compile(r"\$\{[^}]*\}")

HOPPER_KEYS = ("name", "input", "output", "unprocessed", "workspace", "preprocess", "process", "postprocess",
               "environment", "docker")
DOCKER_KEYS = ("image", "data", "env_file")                 # for whoever starts the container, who may add their own
DESIGNED = ("variables", "unattached_folders")              # what only a .stack has


@dataclass(frozen=True)
class Resolved:
    name: str
    hoppers: Tuple[Hopper, ...] = ()


# -- writing -----------------------------------------------------------------------------------

def write(stack: Resolved) -> str:
    """The stack as JSON. Raises ContractError if a hopper can't be one."""
    _check_names(stack.name, [hopper.name for hopper in stack.hoppers])
    items = [item(hopper) for hopper in sorted(stack.hoppers, key=lambda hopper: hopper.name)]
    return as_text({"format": FORMAT, "stack": stack.name, "hoppers": items}) + "\n"


def item(hopper: Hopper) -> Dict[str, Any]:
    """One hopper, resolved: what it is and every setting it runs with."""
    try:
        return _item(hopper)
    except ContractError as error:
        raise ContractError(f"{hopper.name}: {error}") from None


def _item(hopper: Hopper) -> Dict[str, Any]:
    problem = contract.name_problem(hopper.name)
    if problem:
        raise ContractError(problem)
    where = folders.Folders(*(_path(path) for path in astuple(folders.resolve(hopper))))
    environment = {}
    for name, value in hopper.settings.items():
        setting = settings.BY_VARIABLE.get(name)
        if setting is None or setting.place == settings.CONTAINER:
            _check_variable(name, value)
            environment[name] = value
    values = {**settings.DEFAULTS, **settings.read(hopper.settings)}

    def part(place: str) -> Dict[str, Any]:
        return {setting.key: _to_json(setting, values[setting.field]) for setting in settings.of(place)}

    found: Dict[str, Any] = {"name": hopper.name, "input": where.input, "output": where.output,
                             "unprocessed": where.unprocessed}
    usual = folders.beside(where.input, folders.default_workspace(hopper.name))
    if where.workspace != usual:
        found["workspace"] = where.workspace
    runs = hopper.process or contract.read_process(contract.MOVE)
    found["preprocess"] = part(settings.PREPROCESS)
    found["process"] = {**_command(runs), **part(settings.PROCESS)}
    found["postprocess"] = [{**_command(step), **part(settings.POSTPROCESS)} for step in hopper.postprocess]
    found["environment"] = dict(sorted(environment.items()))
    if hopper.docker:
        found["docker"] = docker_in_order(hopper.docker)
    return found


def docker_in_order(docker: Mapping[str, Any]) -> Dict[str, Any]:
    """The docker part: hopper's own keys, then the others by name."""
    return {key: docker[key] for key in [*DOCKER_KEYS, *sorted(set(docker) - set(DOCKER_KEYS))] if key in docker}


def line(item: Mapping[str, Any]) -> str:
    """One hopper's item on one line: how a hopper keeps the ones it has run as."""
    return json.dumps(item, ensure_ascii=False)


def digest(item: Mapping[str, Any]) -> str:
    """The sha256 of one hopper's item, all but its docker part: two programs that mean the
    same hopper have the same digest. How a stack that has drifted from its file is noticed."""
    said = {key: value for key, value in item.items() if key != "docker"}
    return hashlib.sha256(json.dumps(said, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _path(path: str) -> str:
    """A folder as it's written: absolute, and one way only (no slash after it)."""
    if path.startswith("$"):
        raise ContractError(f"{path} is written with a variable, and a stack's JSON has the values")
    if not path.startswith("/"):
        raise ContractError(f"{path} isn't an absolute path")
    return str(PurePosixPath(path))


def _command(command: Command) -> Dict[str, Any]:
    source = command.source
    which = {"name": source.where} if source.kind == contract.STANDARD else {"location": str(source)}
    return {"kind": source.kind, **which, "arguments": list(command.arguments)}


def _to_json(setting: settings.Setting, value: Any) -> Any:
    if isinstance(value, tuple):
        return sorted(value)                                # their order means nothing
    return value * setting.seconds if setting.seconds else value


def as_text(value: Any, indent: str = "") -> str:
    """JSON with a line for each field, and a list of plain values on one line."""
    def plain(one: Any) -> str:
        return json.dumps(one, ensure_ascii=False)
    inside = indent + "  "
    if isinstance(value, dict) and value:
        lines = [f"{inside}{plain(key)}: {as_text(one, inside)}" for key, one in value.items()]
        return "{\n" + ",\n".join(lines) + f"\n{indent}}}"
    if isinstance(value, list) and any(isinstance(one, (dict, list)) for one in value):
        return "[\n" + ",\n".join(inside + as_text(one, inside) for one in value) + f"\n{indent}]"
    return plain(value)


# -- reading -----------------------------------------------------------------------------------

def read(text: str) -> Resolved:
    """A stack from its JSON. Raises ContractError, saying where, for anything that isn't
    one: a misspelt field, a value of the wrong type, one hopper wouldn't take."""
    content = outside(text, ("format", "stack", "hoppers"))
    return Resolved(content["stack"], tuple(each_hopper(content, hopper)))


def outside(text: str, keys: Sequence[str]) -> Dict[str, Any]:
    """What a stack's JSON says, all but its hoppers checked. keys are the ones it can have."""
    try:
        content = json.loads(text, object_pairs_hook=once)
    except json.JSONDecodeError as error:
        raise ContractError(f"it isn't JSON: {error}") from None
    if not isinstance(content, dict):
        raise ContractError("a stack is an object: {\"format\": 1, \"stack\": ..., \"hoppers\": [...]}")
    said = content.get("format")
    if type(said) is not int or said < 1:
        raise ContractError(f"format is needed first: {FORMAT} for this one")
    if said != FORMAT:
        raise ContractError(f"it's in format {said}, and this reads format {FORMAT}: use a newer hopper")
    for key in DESIGNED:
        if key in content and key not in keys:
            raise ContractError(f"it has {key}, so it's a .stack, as it was designed: a .json is one that's been "
                                "resolved, with nothing left to fill in")
    _check_keys(content, keys)
    if not isinstance(content.get("stack"), str):
        raise ContractError("stack is needed: the stack's name")
    if not isinstance(content.get("hoppers"), list):
        raise ContractError("hoppers is a list, of an object for each hopper")
    return content


def each_hopper(content: Mapping[str, Any], read_one: Callable[[Any], Any]) -> List[Any]:
    """What read_one makes of each hopper's item. An error says which hopper it's in."""
    found = []
    for number, one in enumerate(content["hoppers"], 1):
        called = one.get("name") if isinstance(one, dict) and isinstance(one.get("name"), str) else None
        try:
            found.append(read_one(one))
        except ContractError as error:
            raise ContractError(f"{called or f'hopper {number}'}: {error}") from None
    _check_names(content["stack"], [one["name"] for one in content["hoppers"]])
    return found


def once(pairs: Sequence[Tuple[str, Any]]) -> Dict[str, Any]:
    """For json.loads: an object with each key once. The last of two would count, and the other go unseen."""
    found: Dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ContractError(f"{key} is there twice")
        found[key] = value
    return found


def hopper(one: Any) -> Hopper:
    """A hopper from its item: what item() made, or one written by hand."""
    if not isinstance(one, dict):
        raise ContractError("a hopper is an object: {\"name\": ..., \"input\": ...}")
    _check_keys(one, HOPPER_KEYS)
    paths = {key: _string(one, key) for key in ("name", "input", "output", "unprocessed", "workspace")}
    for key in ("name", "input"):
        if not paths[key]:
            raise ContractError(f"{key} is needed")
    problem = contract.name_problem(paths["name"])
    if problem:
        raise ContractError(problem)
    if not paths["input"].startswith("/"):
        raise ContractError(f"input must be an absolute path, not {paths['input']}")

    given: Dict[str, str] = {}
    preprocess = _object(one, "preprocess")
    given.update(_settings(preprocess, settings.PREPROCESS, "preprocess"))
    process = None
    if "process" in one:
        said = _object(one, "process")
        given.update(_settings(said, settings.PROCESS, "process", WORDS))
        process = _named("process", lambda: contract.process_command(_words(said)), [said])[0]
    steps: Tuple[Command, ...] = ()
    listed = one.get("postprocess", [])
    if not isinstance(listed, list) or not all(isinstance(step, dict) for step in listed):
        raise ContractError("postprocess is a list, of an object for each step")
    if listed:
        limits = [_settings(step, settings.POSTPROCESS, "postprocess", WORDS) for step in listed]
        default = {s.variable: str(s.default) for s in settings.of(settings.POSTPROCESS)}
        if any({**default, **limit} != {**default, **limits[0]} for limit in limits):
            raise ContractError("postprocess: every step's timeout_seconds has to be the same, for now "
                                "(hopper has one limit for all its steps)")
        given.update(limits[0])
        steps = _named("postprocess", lambda: contract.step_commands([_words(step) for step in listed]), listed)
    for name, value in _object(one, "environment").items():
        if not isinstance(value, str):
            raise ContractError(f"environment: {name} is text, in quotes, not {json.dumps(value)}")
        setting = settings.BY_VARIABLE.get(name)
        if name in contract.SHAPE or (setting and setting.place != settings.CONTAINER):
            belongs = f"in {setting.place}, as {setting.key}" if setting else "among the hopper's own fields"
            raise ContractError(f"environment: {name} belongs {belongs}")
        _check_variable(name, value, "environment: ")
        given[name] = value
    return Hopper(paths["name"], paths["input"], paths["output"], paths["unprocessed"], paths["workspace"],
                  process, steps, given, _docker(_object(one, "docker")))


def _docker(said: Mapping[str, Any]) -> Dict[str, Any]:
    """What's for whoever starts the container. Any key of its own will do, but not a slip of the pen."""
    files = said.get("env_file")
    if "env_file" in said and not isinstance(files, str) and not (
            isinstance(files, list) and files and all(isinstance(one, str) for one in files)):
        raise ContractError(f"docker: env_file is a file's name, or a list of them, not {json.dumps(files)}")
    for key in said:
        if key not in DOCKER_KEYS and difflib.get_close_matches(key, DOCKER_KEYS, n=1, cutoff=0.8):
            _check_keys({key: None}, DOCKER_KEYS, "docker: ")
        if key in ("image", "data"):
            _string(said, key, "docker: ")
    return dict(said)


WORDS = ("kind", "location", "name", "arguments")           # a processor's or a step's, beside its limits


def _settings(said: Mapping[str, Any], place: str, where: str, others: Iterable[str] = ()) -> Dict[str, str]:
    """One part's settings, as hopper's variables have them."""
    known = {setting.key: setting for setting in settings.of(place)}
    _check_keys(said, (*others, *known), f"{where}: ")
    found = {}
    for key, setting in known.items():
        if key in said:
            try:
                found[setting.variable] = _from_json(setting, said[key])
            except ContractError as error:
                raise ContractError(f"{where}: {error}") from None
    return found


def _from_json(setting: settings.Setting, value: Any) -> str:
    key = setting.key
    if isinstance(setting.default, int):
        if type(value) is not int:
            raise ContractError(f"{key} is a whole number, not {json.dumps(value)}")
        if setting.seconds and value % setting.seconds:
            raise ContractError(f"{key} has to be whole minutes for now ({value} isn't a multiple of 60)")
        text = str(value // (setting.seconds or 1))
    elif isinstance(setting.default, tuple):
        if not isinstance(value, list) or not all(isinstance(one, str) for one in value):
            raise ContractError(f"{key} is a list of text")
        if any(not one or re.search(r"\s", one) for one in value):
            raise ContractError(f"{key} can't have a space in one, nor an empty one")
        if not value:
            raise ContractError(f"{key} can't be empty: leave it out for hopper's own")
        text = " ".join(value)
    else:
        if not isinstance(value, str):
            raise ContractError(f"{key} is text, in quotes, not {json.dumps(value)}")
        text = value
    setting.read(text, key)                                 # raises, naming the key, if hopper wouldn't take it
    return text


def _words(said: Mapping[str, Any]) -> List[str]:
    """A processor or a step as the words hopper's own setting would have."""
    kind = said.get("kind")
    if kind not in (contract.STANDARD, contract.GIT, contract.PATH):
        raise ContractError(f"kind is needed: standard, git or path{f', not {json.dumps(kind)}' if kind else ''}")
    which, other = ("name", "location") if kind == contract.STANDARD else ("location", "name")
    if other in said:
        raise ContractError("a standard one has a name, no location" if kind == contract.STANDARD else
                            f"a {kind} one has a location, no name: it's called what its folder is")
    if not _string(said, which):
        raise ContractError(f"{which} is needed for a {kind} one")
    arguments = said.get("arguments", [])
    if not isinstance(arguments, list) or not all(isinstance(one, str) for one in arguments):
        raise ContractError("arguments is a list of text")
    return [said[which], *arguments]


def _named(where: str, made, said: Sequence[Mapping[str, Any]]) -> Tuple[Command, ...]:
    """The commands made() gives, each checked to be the kind it's said to be."""
    try:
        found = made()
        found = found if isinstance(found, tuple) else (found,)
        for command, one in zip(found, said):
            if command.source.kind != one["kind"]:
                shape = {contract.STANDARD: "one of hopper's own", contract.GIT: "a repository's address",
                         contract.PATH: "an absolute path to a folder"}[one["kind"]]
                raise ContractError(f"{command.source} isn't {shape}, and its kind is {one['kind']}")
    except ContractError as error:
        said_by_env = re.compile(rf"^({contract.PROCESS}|{contract.POSTPROCESS}): ")
        raise ContractError(f"{where}: {said_by_env.sub('', str(error))}") from None
    return found


# -- checks both ways ----------------------------------------------------------------------------

def _check_names(stack: str, names: Sequence[str]) -> None:
    if not NAME.fullmatch(stack or ""):
        raise ContractError(f"stack: {stack!r} must be lower-case letters, digits, - or _, "
                            "starting with a letter or digit")
    for name in names:
        if names.count(name) > 1:
            raise ContractError(f"two hoppers are called {name}")


def _check_variable(name: str, value: str, where: str = "") -> None:
    """A variable for a hopper's environment: not a setting that isn't one, nor a secret's value."""
    if name in settings.SECRETS:
        if not REFERENCE.fullmatch(value):
            raise ContractError(f"{where}{name} is a secret: write a reference (${{{name}}}), never its value")
    elif name.startswith("HOPPER_") and name not in settings.BY_VARIABLE:
        raise ContractError(f"{where}{name} isn't one of hopper's settings")


def _check_keys(said: Mapping[str, Any], known: Iterable[str], where: str = "") -> None:
    known = list(known)
    for key in said:
        if key not in known:
            close = difflib.get_close_matches(key, known, n=1, cutoff=0.5)
            hint = f"did you mean {close[0]}?" if close else f"it can have {', '.join(known)}"
            raise ContractError(f"{where}{key!r} isn't something it has ({hint})")


def _object(said: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    found = said.get(key, {})
    if not isinstance(found, dict):
        raise ContractError(f"{key} is an object, {{...}}")
    return found


def _string(said: Mapping[str, Any], key: str, where: str = "") -> Optional[str]:
    found = said.get(key)
    if found is not None and not isinstance(found, str):
        raise ContractError(f"{where}{key} is text, in quotes, not {json.dumps(found)}")
    return found
