"""manifest: what a processor or a postprocessor says about itself, in the
hopper.toml at the top of its folder. Every part is optional.

hopper runs any folder with a process (or a postprocess) at its top, so
nothing has to be said. What is said is used by:

- hopper: ``consumes`` (its web UI) and ``needs.docker`` (``hopper check``)
- hopper-yard: the rest, as fields instead of one command line, read at the
  version a hopper is pinned to, so the form matches the code that runs

    about = "Renames movies and TV shows with FileBot"
    consumes = false                 # true: its inputs become something new (an mkv in, an
                                     # mp4 out), so they're neither placed nor set aside

    [[arguments]]                    # after its name, in order
    name = "database"
    about = "where FileBot looks titles up"
    choices = ["TheMovieDB", "TheTVDB", "AniDB"]
    required = true

    [[arguments]]
    name = "format"
    about = "FileBot's naming format"
    example = "{ny} {vf}"

    [[options]]                      # after the arguments, each by its flag
    flag = "--file-filter"
    value = "EXPRESSION"             # takes a value; leave it out for a switch
    about = "which files FileBot takes"
    example = "f.video && minutes >= 3"

    [needs]
    docker = true                    # it runs tool containers (the socket)

    [[needs.variables]]              # from the stack's env file
    name = "CALIBRE_LIBRARY"
    about = "the Calibre library, on the NAS"
    secret = false

read() returns what it could use and a list of what's wrong with the rest, and
never refuses one: None means it doesn't say.
"""
from __future__ import annotations

import re
import tomllib

FILE = "hopper.toml"
WORD = re.compile(r"[A-Za-z0-9_.-]+")
FLAG = re.compile(r"-{1,2}[A-Za-z0-9][A-Za-z0-9_.-]*")
VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
TEXT_MOST = 400

ARGUMENT_KEYS = {"name": str, "about": str, "choices": list, "default": str, "example": str, "required": bool}
OPTION_KEYS = {"flag": str, "value": str, "about": str, "example": str}
VARIABLE_KEYS = {"name": str, "about": str, "secret": bool, "required": bool}


def read(text: str) -> tuple[dict, list[str]]:
    """What it says, and what's wrong with it (each a sentence). Anything that can't be
    used is left out, never guessed."""
    problems: list[str] = []
    try:
        content = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return empty(), [f"{FILE} isn't TOML: {error}"]
    manifest = empty()
    for key in content:
        if key not in ("about", "consumes", "arguments", "options", "needs"):
            problems.append(f"{FILE} has {key!r}, which means nothing here")
    if isinstance(content.get("about"), str):
        manifest["about"] = content["about"][:TEXT_MOST]
    manifest["arguments"] = items(content, "arguments", ARGUMENT_KEYS, "name", WORD, problems)
    manifest["options"] = items(content, "options", OPTION_KEYS, "flag", FLAG, problems)
    if isinstance(content.get("consumes"), bool):
        manifest["consumes"] = content["consumes"]
    elif "consumes" in content:
        problems.append("consumes is true or false")
    for argument in manifest["arguments"]:
        choices = argument.get("choices")
        if choices is not None and not all(isinstance(c, str) for c in choices):
            problems.append(f"argument {argument['name']}'s choices are words, in quotes")
            del argument["choices"]
    needs = content.get("needs", {})
    if not isinstance(needs, dict):
        problems.append("needs is a table: [needs]")
        needs = {}
    if isinstance(needs.get("docker"), bool):
        manifest["needs"]["docker"] = needs["docker"]
    elif "docker" in needs:
        problems.append("needs.docker is true or false")
    manifest["needs"]["variables"] = items(needs, "variables", VARIABLE_KEYS, "name", VARIABLE, problems,
                                           where="needs.variables")
    for variable in manifest["needs"]["variables"]:
        if variable["name"].startswith("HOPPER_"):
            problems.append(f"{variable['name']} is a hopper setting, not a variable the processor needs")
    manifest["needs"]["variables"] = [v for v in manifest["needs"]["variables"]
                                      if not v["name"].startswith("HOPPER_")]
    return manifest, problems


def empty() -> dict:
    return {"about": None, "consumes": None, "arguments": [], "options": [],
            "needs": {"docker": None, "variables": []}}


def items(content: dict, key: str, known: dict, name_key: str, name_rule: re.Pattern,
          problems: list[str], where: str | None = None) -> list[dict]:
    """A list of tables ([[key]]), each kept with the keys it should have, of
    the types they should be; one without a good name is left out."""
    where = where or key
    found = content.get(key, [])
    if not isinstance(found, list):
        problems.append(f"{where} is a list of tables: [[{where}]]")
        return []
    kept: list[dict] = []
    for index, item in enumerate(found, 1):
        if not isinstance(item, dict):
            problems.append(f"{where} {index} isn't a table")
            continue
        name = item.get(name_key)
        if not isinstance(name, str) or not name_rule.fullmatch(name):
            problems.append(f"{where} {index} has no good {name_key} ({name!r})")
            continue
        entry = {}
        for field, value in item.items():
            if field not in known:
                problems.append(f"{where} {name} has {field!r}, which means nothing here")
            elif not isinstance(value, known[field]):
                problems.append(f"{where} {name}'s {field} should be {known[field].__name__}")
            else:
                entry[field] = value[:TEXT_MOST] if isinstance(value, str) else value
        if any(other[name_key] == name for other in kept):
            problems.append(f"{where} has {name} twice")
            continue
        kept.append(entry)
    return kept
