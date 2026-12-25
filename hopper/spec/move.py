"""move: what the rules of hopper's own processor do, without running it.

    move *.pdf *.epub books/{parent}/{name} *.jpg {mtime:%Y/%m}/{name}

How a rule is read is ``rules``'. Globs with no destination, or no tokens at all,
place files as they arrived.

``reaches`` is what the graph needs: whether a rule can put a file in a folder
of the output.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

from .contract import quote
from .rules import DEFAULT_TEMPLATE, Rule, is_template
from .rules import split as rules           # move's arguments as its rules, in order

FIELD = re.compile(r"\{[^{}]*\}")
CHOOSE = re.compile(r"\{choose:(\d+)\}")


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
    below it)."""
    return bool(Routes(arguments).into(folder))


class Routes:
    """Where move, with these arguments, puts files: read once, to be asked of many folders.

    A name with a field in it could be anything that fits around the field, so this errs towards
    yes. A rule whose globs are still to be typed ("") counts, since it says where its files are
    to go; "" on its own, which is none, places nothing."""

    def __init__(self, arguments: Sequence[str]):
        self.anywhere: List[Tuple[int, Rule]] = []              # a field decides the first folder
        self.by_first: Dict[str, List[Tuple[int, Rule]]] = {}   # it's named outright
        for place, rule in enumerate(rules(arguments) or [Rule([], None)]):
            if not (rule.destination or not rule.globs or any(rule.globs)):
                continue
            first, _, _ = (rule.destination or DEFAULT_TEMPLATE).partition("/")
            named = first and first != "." and not is_template(first)
            (self.by_first.setdefault(first, []) if named else self.anywhere).append((place, rule))

    def into(self, folder: str) -> List[Rule]:
        """The rules that can put a file in this folder of the output, or below it, in order."""
        first = folder.partition("/")[0]
        found = sorted(self.by_first.get(first, []) + self.anywhere, key=lambda one: one[0])
        return [rule for _, rule in found if _reaches(rule.destination or DEFAULT_TEMPLATE, folder)]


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
