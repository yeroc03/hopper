"""move: the rules of hopper's own processor, read without running it.

    move *.pdf *.epub books/{parent}/{name} *.jpg {mtime:%Y/%m}/{name}

Globs, then the destination they go to; the first rule that names a file takes
it. A token with a {field} in it is a destination, any other a glob. Globs with
no destination, or no tokens at all, place files as they arrived. The processor
itself (``library/processors/move``, which runs without hopper) says what each
field is; a test holds the two to the same reading.

``reaches`` is what the graph needs: whether a rule can put a file in a folder
of the output.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Sequence

from .contract import quote

DEFAULT_TEMPLATE = "{parent}/{name}"        # where a file goes when no destination says
FIELD = re.compile(r"\{[^{}]*\}")
CHOOSE = re.compile(r"\{choose:(\d+)\}")


@dataclass
class Rule:
    """Globs, then where they go. No destination: as they arrived. No globs: every file
    left, so only the last rule may have none."""
    globs: List[str]
    destination: Optional[str]


def is_template(token: str) -> bool:
    return "{" in token or "}" in token


def rules(arguments: Sequence[str]) -> List[Rule]:
    """move's arguments as its rules, in order; none at all when there are no arguments."""
    found: List[Rule] = []
    globs: List[str] = []
    for token in arguments:
        if is_template(token):
            found.append(Rule(globs, token))
            globs = []
        else:
            globs.append(token)
    if globs:
        found.append(Rule(globs, None))
    return found


def write(word: str, given: Sequence[Rule]) -> str:
    """HOPPER_PROCESS for move with these rules: the word, then a rule a line (hopper reads
    new lines as spaces). A glob that matches nothing is written ""."""
    def shown(token: str) -> str:
        return quote(token) if token else '""'
    lines = [word] + [" ".join([shown(glob) for glob in rule.globs]
                               + ([shown(rule.destination)] if rule.destination else []))
                      for rule in given]
    return "\n".join(line for line in lines if line)


def chosen_branches(folder: str) -> Optional[List[str]]:
    """The names one folder of a destination can have when its only field is {choose:N}
    (enc{choose:3}: enc0, enc1, enc2); None when another field decides it."""
    found = CHOOSE.findall(folder)
    if len(found) != 1 or is_template(CHOOSE.sub("", folder)):
        return None
    return [CHOOSE.sub(str(number), folder) for number in range(int(found[0]))]


def branches(arguments: Sequence[str]) -> List[str]:
    """The folders at the top of its output that move's rules name outright, in order: a
    splitter's branches (pdfs, enc0, enc1). Not the ones files' own names decide."""
    found: List[str] = []
    for rule in rules(arguments):
        first, inside, _rest = (rule.destination or DEFAULT_TEMPLATE).partition("/")
        if not inside:
            continue                        # {name}: into the output itself
        for name in chosen_branches(first) or ([] if is_template(first) else [first]):
            if name not in found:
                found.append(name)
    return found


def reaches(arguments: Sequence[str], folder: str) -> bool:
    """Whether move, with these arguments, can put a file in a folder of its output (or
    below it). A name with a field in it could be anything that fits around the field, so
    this errs towards yes. A rule whose globs are still to be typed ("") counts, since it
    says where its files are to go; "" on its own, which is none, places nothing."""
    return any(_reaches(rule.destination or DEFAULT_TEMPLATE, folder)
               for rule in rules(arguments) or [Rule([], None)]
               if rule.destination or not rule.globs or any(rule.globs))


def _reaches(destination: str, folder: str) -> bool:
    places = [place for place in destination.split("/") if place not in ("", ".")][:-1]
    for name in folder.split("/"):
        if not places:
            return False                    # its files land above this folder
        place = places.pop(0)
        if "{parent" in place:
            return True                     # any number of folders, called anything
        if not _could_be(place, name):
            return False
    return True


def _could_be(place: str, name: str) -> bool:
    """Whether one folder of a destination could be called this."""
    chosen = chosen_branches(place)
    if chosen is not None:
        return name in chosen
    fixed = FIELD.split(place)
    if any(is_template(text) for text in fixed):
        return True                         # {mtime:%Y/%m} was cut at its /, or {{ is a brace
    return re.fullmatch(".*".join(re.escape(text) for text in fixed), name, re.DOTALL) is not None
