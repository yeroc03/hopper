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
"""
from __future__ import annotations

import hashlib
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


# Every field, with a value to try a template on.
SAMPLE = {"parent": "a", "name": "b.c", "stem": "b", "suffix": ".c",
          "date": Date(datetime(2026, 1, 2)), "mtime": Date(datetime(2026, 1, 2)),
          "choose": Choose("a")}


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
    if not fields:
        raise RuleError(f"{text!r} has no field: write {{name}} (or another) for the file's name")
    if text.startswith("/") or ".." in text.split("/"):
        raise RuleError(f"{text!r}: a destination is a path inside the output (no leading /, no ..)")
    try:
        text.format_map(SAMPLE)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise RuleError(f"{text!r}: {exc}") from None


def destination(text: str, rel: str, mtime: float, started: datetime) -> Optional[PurePosixPath]:
    """A template filled in for one file: rel is its path, mtime when it was last modified,
    started when the job ran. A path inside the output, or None when nothing is left of it."""
    p = PurePosixPath(rel)
    values = {"parent": "" if p.parent == PurePosixPath(".") else str(p.parent),
              "name": p.name, "stem": p.stem, "suffix": p.suffix,
              "date": Date(started), "mtime": Date(datetime.fromtimestamp(mtime)),
              "choose": Choose(p.parts[0])}
    parts = [x for x in text.format_map(values).split("/") if x not in ("", ".")]
    return PurePosixPath(*parts) if parts else None
