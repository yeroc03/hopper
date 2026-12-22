"""rules: files chosen by globs, and the names a template gives them.

    *.pdf *.epub books/{parent}/{name} *.jpg {mtime:%Y/%m}/{name}

Globs, then the destination they go to; the first rule that names a file takes
it. A token with a {field} in it is a destination, any other a glob. A rule with
no globs takes every file left, so only the last may have none.

The one place these are read: by hopper's own processor, move, by its steps
(delete and cleanup take globs alone), by the graph (``move``), and by hop.

**Globs** are pathlib's own (``PurePath.full_match``, Python 3.13), matched
against the file's path inside the job, with case ignored:

    *.jpg          a name, at any depth: a.jpg, Album/CD1/a.JPG
    CD1/*.jpg      a folder and a name, at any depth: Album/CD1/a.jpg
    /*.jpg         a leading / anchors at the top: a.jpg, but not Album/a.jpg
    Sample/**      everything under any folder called Sample
    **/*.nfo       ** is any number of folders (the same as *.nfo here)

``*``, ``?`` and ``[...]`` never match across a ``/``: ``Album/*.jpg``
matches ``Album/a.jpg`` but not ``Album/CD1/a.jpg``. A ``**`` at the end
needs at least one more part: ``Sample/**`` matches the files inside a
Sample folder, not a file called Sample.

**Destinations** have the fields in ``SAMPLE``; docs/builtins.md says what each is.
Two of them, {num} and {repeat}, are for a name that's taken: empty at first, then a
number, or a text repeated. ``destination`` is told which number to use, and ``Numbered``
reads the numbers off the names already there.
"""
from __future__ import annotations

import hashlib
import re
import string
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import List, Optional, Sequence

DEFAULT_TEMPLATE = "{parent}/{name}"        # where a file goes when no destination says


class RuleError(Exception):
    """The rules can't be used. The message says what's wrong with them."""


# -- globs ------------------------------------------------------------------------------------

def match(rel: str, pattern: str) -> bool:
    """Whether a relative path (with /) matches one glob: pathlib's full_match, case
    ignored, with a pattern that doesn't start with / allowed to start in any folder."""
    if not pattern.strip("/"):
        return False                        # "" and "/" name nothing
    anchored = pattern if pattern.startswith("/") else "/**/" + pattern
    return PurePosixPath("/" + rel).full_match(anchored, case_sensitive=False)


def matching(rel: str, patterns: Sequence[str]) -> Optional[str]:
    """The first of the globs that a path matches, or None."""
    for pattern in patterns:
        if match(rel, pattern):
            return pattern
    return None


# -- rules ------------------------------------------------------------------------------------

@dataclass
class Rule:
    """Globs, then where they go. No destination: as they arrived. No globs: every file
    left, so only the last rule may have none."""
    globs: List[str]
    destination: Optional[str]

    def names(self, rel: str) -> bool:
        """Whether this rule is for this file."""
        return not self.globs or matching(rel, self.globs) is not None


def is_template(token: str) -> bool:
    return "{" in token or "}" in token


def split(tokens: Sequence[str]) -> List[Rule]:
    """The tokens as rules, in order; none at all when there are no tokens. Nothing is
    checked, so rules still being typed can be read."""
    found: List[Rule] = []
    globs: List[str] = []
    for token in tokens:
        if is_template(token):
            found.append(Rule(globs, token))
            globs = []
        else:
            globs.append(token)
    if globs:
        found.append(Rule(globs, None))
    return found


def parse(tokens: Sequence[str], default: str = DEFAULT_TEMPLATE) -> List[Rule]:
    """The tokens as rules, checked, each with its destination: default where none is
    written. No tokens is one rule, every file. Raises RuleError."""
    found = split(tokens) or [Rule([], None)]
    for rule in found:
        if rule.destination is not None:
            check_template(rule.destination)
    for rule in found[:-1]:
        if not rule.globs:
            raise RuleError(f"{rule.destination!r} has no globs, so it takes every file and the rules "
                            "after it would never be used: give it globs, or put it last")
    return [Rule(rule.globs, rule.destination or default) for rule in found]


# -- destinations -----------------------------------------------------------------------------

class Date:
    """A time in a template: strftime codes as its format, %Y-%m-%d when there's none."""
    def __init__(self, dt: datetime):
        self.dt = dt

    def __format__(self, spec: str) -> str:
        return self.dt.strftime(spec or "%Y-%m-%d")


class Choose:
    """{choose:N}: one of 0 .. N-1, the same every time for the same release (the
    top of the file's path), from a SHA-256 of its name: Python's hash() changes
    with every start, so it can't be used."""
    def __init__(self, release: str):
        self.release = release

    def __format__(self, spec: str) -> str:
        if not spec.isdigit() or int(spec) < 1:
            raise ValueError("{choose} needs how many to choose from: {choose:3}")
        digest = hashlib.sha256(self.release.encode("utf-8", "surrogateescape")).digest()
        return str(int.from_bytes(digest[:8], "big") % int(spec))


NUM = " (%d)"                               # {num}'s text and {repeat}'s, when none is given
REPEAT = " (copy)"
DIGITS = re.compile(r"%(0\d+)?d")
MARK = "\0"                                 # stands for any number: no file name has one


class Num:
    """{num: (%d)}: its text, with a number where %d is. Nothing for the number 0."""
    def __init__(self, number: int):
        self.number = number

    def __format__(self, spec: str) -> str:
        if spec and (len(DIGITS.findall(spec)) != 1 or spec.count("%") != 1):
            raise ValueError("{num} needs one %d for the number: {num: (%d)}")
        if self.number == MARK:
            return DIGITS.sub(MARK, spec or NUM)
        return (spec or NUM) % self.number if self.number else ""


class Repeat:
    """{repeat: (copy)}: its text, a number of times."""
    def __init__(self, number: int):
        self.number = number

    def __format__(self, spec: str) -> str:
        if "/" in spec:
            raise ValueError("{repeat}'s text can't have a / in it")
        return (spec or REPEAT) * self.number


# Every field, with a value to try a template on.
SAMPLE = {"parent": "a", "name": "b.c", "stem": "b", "suffix": ".c",
          "date": Date(datetime(2026, 1, 2)), "mtime": Date(datetime(2026, 1, 2)),
          "choose": Choose("a"), "num": Num(1), "repeat": Repeat(1)}
NUMBERED = ("num", "repeat")


def number_field(text: str) -> Optional[str]:
    """Which of {num} and {repeat} a template has, if it has one."""
    return next((f for _, f, _, _ in string.Formatter().parse(text) if f in NUMBERED), None)


def check_template(text: str) -> None:
    """Raise RuleError, saying what's wrong, if a destination can't be used."""
    try:
        fields = [f for _, f, _, _ in string.Formatter().parse(text) if f is not None]
    except ValueError as exc:
        raise RuleError(f"{text!r}: {exc}") from None
    for f in fields:
        if f not in SAMPLE:
            raise RuleError(f"{text!r}: no field {{{f}}}; the fields are "
                            + " ".join("{%s}" % f for f in SAMPLE))
    if sum(f in NUMBERED for f in fields) > 1:
        raise RuleError(f"{text!r}: one {{num}} or {{repeat}} is enough")
    if not fields:
        raise RuleError(f"{text!r} has no field: write {{name}} (or another) for the file's name")
    if text.startswith("/") or ".." in text.split("/"):
        raise RuleError(f"{text!r}: a destination is a path inside the output (no leading /, no ..)")
    try:
        _fill(text, SAMPLE)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise RuleError(f"{text!r}: {exc}") from None


def _fill(text: str, values: dict) -> str:
    """The template with its fields filled in: what str.format does, but there's one space
    around a number, never two and never a stray one, so {stem}{num} and {stem} {num} are the
    same. An empty one takes the space before it along; a text's own first space is left out
    where there's one already, and at the start of a name."""
    filled = ""
    for before, field, spec, conversion in string.Formatter().parse(text):
        filled += before
        if field is None:
            continue
        value = format(string.Formatter().convert_field(values[field], conversion), spec)
        if field in NUMBERED and not value:
            filled = filled.removesuffix(" ")
        elif field in NUMBERED and filled[-1:] in ("", " ", "/"):
            value = value.removeprefix(" ")
        filled += value
    return filled


def destination(text: str, rel: str, mtime: float, started: datetime, number: int = 0) -> Optional[PurePosixPath]:
    """A template filled in for one file: rel is its path, mtime when it was last modified,
    started when the job ran, number what {num} or {repeat} is (0: nothing). A path inside the
    output, or None when nothing is left of it."""
    p = PurePosixPath(rel)
    values = {"parent": "" if p.parent == PurePosixPath(".") else str(p.parent),
              "name": p.name, "stem": p.stem, "suffix": p.suffix,
              "date": Date(started), "mtime": Date(datetime.fromtimestamp(mtime)),
              "choose": Choose(p.parts[0]), "num": Num(number), "repeat": Repeat(number)}
    parts = [x for x in _fill(text, values).split("/") if x not in ("", ".")]
    return PurePosixPath(*parts) if parts else None


class Numbered:
    """The numbers in the names a template with {num} or {repeat} gives one file. ``folder`` is
    where those names are in the output: they're files' names, or folders', when the number
    is in a folder's."""

    def __init__(self, text: str, rel: str, mtime: float, started: datetime):
        self.name = lambda number: destination(text, rel, mtime, started, number).parts[self.at]
        one, two = (destination(text, rel, mtime, started, number).parts for number in (1, 2))
        self.at = next(i for i, (a, b) in enumerate(zip(one, two)) if a != b)
        self.folder = PurePosixPath(*one[:self.at])
        self.pattern = None
        if number_field(text) == "num":
            self.pattern = re.compile(re.escape(self.name(MARK)).replace(re.escape(MARK), r"(\d+)"))

    def number_of(self, name: str) -> Optional[int]:
        """The number in one of the names; None for any other name, or one without a number."""
        if self.pattern is not None:
            found = self.pattern.fullmatch(name)
            return int(found[1]) if found else None
        number = 1
        while len(self.name(number)) < len(name):       # {repeat}: longer each time
            number += 1
        return number if self.name(number) == name else None
